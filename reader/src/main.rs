#![forbid(unsafe_code)]

use anyhow::{Context, Result, ensure};
use inklab::{
    cache::{Policy, Stats, Window},
    packed::{self, TEXT_COLS, TEXT_ROWS},
};
use rbook::{Epub, epub::reader::LinearBehavior};
use roxmltree::{Document, Node, ParsingOptions};
use std::{env, fs::File, io::Cursor, io::Read, path::Path, time::Instant};

const MIB: usize = 1024 * 1024;

#[derive(Default)]
struct Body {
    paragraphs: Vec<String>,
    current: String,
}

impl Body {
    fn flush(&mut self) {
        let paragraph = self
            .current
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ");
        if !paragraph.is_empty() {
            self.paragraphs.push(paragraph);
        }
        self.current.clear();
    }

    fn visit(&mut self, node: Node<'_, '_>, depth: usize) -> Result<()> {
        ensure!(depth < 128, "XHTML nesting too deep");
        if node.is_text() {
            self.current.push_str(node.text().unwrap_or_default());
            return Ok(());
        }
        if !node.is_element() {
            return Ok(());
        }
        let tag = node.tag_name().name();
        if matches!(
            tag,
            "nav" | "script" | "style" | "noscript" | "template" | "svg" | "iframe" | "object"
        ) || node.has_attribute("hidden")
            || node.attribute("aria-hidden") == Some("true")
            || node.attribute("role") == Some("navigation")
        {
            return Ok(());
        }
        let block = matches!(
            tag,
            "p" | "br"
                | "div"
                | "li"
                | "section"
                | "article"
                | "blockquote"
                | "h1"
                | "h2"
                | "h3"
                | "h4"
                | "h5"
                | "h6"
                | "td"
                | "th"
                | "pre"
                | "figcaption"
        );
        if block {
            self.flush();
        }
        for child in node.children() {
            self.visit(child, depth + 1)?;
        }
        if block {
            self.flush();
        }
        Ok(())
    }
}

fn chapter(xml: &str) -> Result<String> {
    // Permit the simple EPUB3 HTML declaration without enabling DTD processing.
    // A second declaration or a subset still reaches the DTD-disabled parser.
    let cleaned;
    let xml = if let Some((before, rest)) = xml.split_once("<!DOCTYPE")
        && let Some((name, after)) = rest.split_once('>')
        && name.starts_with(char::is_whitespace)
        && name.trim() == "html"
    {
        cleaned = format!("{before}{after}");
        &cleaned
    } else {
        xml
    };
    let doc = Document::parse_with_options(
        xml,
        ParsingOptions {
            nodes_limit: 150_000,
            allow_dtd: false,
            ..Default::default()
        },
    )?;
    let body = doc
        .root_element()
        .children()
        .find(|n| n.is_element() && n.tag_name().name() == "body")
        .context("Missing XHTML body")?;
    let mut out = Body::default();
    out.visit(body, 0)?;
    out.flush();
    Ok(out.paragraphs.join("\n\n"))
}

fn extract(path: &Path) -> Result<Vec<String>> {
    Ok(publication(path, None)?.2)
}

fn publication(path: &Path, cover: Option<&mut Vec<u8>>) -> Result<(String, String, Vec<String>)> {
    let mut bytes = Vec::new();
    let file = File::open(path)?;
    ensure!(file.metadata()?.is_file(), "Expected a regular EPUB file");
    file.take((12 * MIB + 1) as u64).read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= 12 * MIB, "EPUB exceeds 12 MiB");
    // Preflight archive metadata before rbook reads the package and spine.
    {
        let mut zip = zip::ZipArchive::new(Cursor::new(&bytes))?;
        ensure!(
            zip.len() <= 4096
                && zip
                    .decompressed_size()
                    .is_some_and(|n| n <= (64 * MIB) as u128),
            "Archive exceeds import limits"
        );
        for i in 0..zip.len() {
            let entry = zip.by_index_raw(i)?;
            ensure!(
                !entry.encrypted() && entry.size() <= (12 * MIB) as u64,
                "Encrypted or oversized ZIP entry"
            );
        }
    }
    let epub = Epub::read(Cursor::new(bytes)).context("EPUB metadata")?;
    let mut chapters = Vec::new();
    let mut total = 0;
    let reader = epub
        .reader_builder()
        .linear_behavior(LinearBehavior::LinearOnly)
        .create();
    for item in reader {
        let data = item.context("Reading spine item")?;
        let item = data.manifest_entry();
        if item.properties().has_property("nav") || item.kind().as_str() != "application/xhtml+xml"
        {
            continue;
        }
        total += data.content().len();
        ensure!(total <= 12 * MIB, "Spine exceeds 12 MiB");
        let text = chapter(data.content()).context("Extracting XHTML")?;
        if !text.is_empty() {
            chapters.push(text);
        }
    }
    ensure!(!chapters.is_empty(), "No readable linear XHTML chapters");
    if let Some(out) = cover
        && let Some(image) = epub.manifest().cover_image()
        && matches!(
            image.kind().as_str(),
            "image/jpeg" | "image/png" | "image/webp" | "image/gif"
        )
        && let Ok(bytes) = image.read_bytes()
    {
        *out = bytes;
    }
    let metadata = epub.metadata();
    let title = metadata
        .title()
        .map(|item| item.value().to_owned())
        .unwrap_or_default();
    let author = metadata
        .creators()
        .next()
        .map(|item| item.value().to_owned())
        .unwrap_or_default();
    Ok((title, author, chapters))
}

// Each chapter starts on a fresh page. Wrap by Unicode scalar, not UTF-8 byte.
fn paginate(chapters: &[String]) -> Vec<String> {
    let mut pages = Vec::new();
    for text in chapters {
        let mut lines = Vec::new();
        for paragraph in text.split("\n\n") {
            if !lines.is_empty() && lines.len() % TEXT_ROWS != 0 {
                lines.push(String::new());
            }
            let mut line = String::new();
            let mut width = 0;
            for word in paragraph.split_whitespace() {
                if width > 0 && width + 1 + word.chars().count() > TEXT_COLS {
                    lines.push(std::mem::take(&mut line));
                    width = 0;
                }
                if width > 0 {
                    line.push(' ');
                    width += 1;
                }
                for ch in word.chars() {
                    if width == TEXT_COLS {
                        lines.push(std::mem::take(&mut line));
                        width = 0;
                    }
                    line.push(ch);
                    width += 1;
                }
            }
            if !line.is_empty() {
                lines.push(line);
            }
        }
        pages.extend(lines.chunks(TEXT_ROWS).map(|rows| rows.join("\n")));
    }
    pages
}

fn forward(pages: &[String], mut display: impl FnMut(u32, &packed::Mono)) -> Stats {
    const SLOTS: usize = 7;
    let total = pages.len() as u32;
    let mut cache = Window::new(SLOTS, Policy::Smart, total);
    let mut slots: Vec<packed::Mono> = Vec::with_capacity(SLOTS);
    slots.resize_with(SLOTS, || [255; packed::LEN]);
    for page in 1..=total {
        let turn = cache.turn(page);
        if !turn.hit {
            packed::render_text(&mut slots[turn.slot], &pages[page as usize - 1]);
        }
        display(page, &slots[turn.slot]);
        while let Some((slot, next)) = cache.prefetch() {
            packed::render_text(&mut slots[slot], &pages[next as usize - 1]);
        }
    }
    cache.stats
}

fn main() -> Result<()> {
    let path = env::args_os().nth(1).context("Usage: reader BOOK.epub")?;
    let start = Instant::now();
    if env::args_os().nth(2).as_deref() == Some(std::ffi::OsStr::new("--room-text")) {
        use std::io::Write;
        let mut cover = Vec::new();
        let include_cover =
            env::args_os().nth(3).as_deref() == Some(std::ffi::OsStr::new("--cover"));
        let (title, author, chapters) =
            publication(Path::new(&path), include_cover.then_some(&mut cover))?;
        let mut out = std::io::stdout().lock();
        if include_cover {
            out.write_all(&(cover.len() as u32).to_le_bytes())?;
            out.write_all(&cover)?;
        }
        for field in [title, author].into_iter().chain(chapters) {
            out.write_all(&(field.len() as u32).to_le_bytes())?;
            out.write_all(field.as_bytes())?;
        }
        return Ok(());
    }
    let chapters = extract(Path::new(&path))?;
    let pages = paginate(&chapters);
    if env::args_os().nth(2).as_deref() == Some(std::ffi::OsStr::new("--ao5-pages")) {
        use std::io::Write;
        ensure!(
            inklab::WIDTH == 1272,
            "Use --features inklab/amaro for the AO5 panel"
        );
        ensure!(
            (1..=16384).contains(&pages.len()),
            "Book outside AO5 page limit"
        );
        let mut frame = vec![0u8; packed::LEN];
        let mut out = std::io::stdout().lock();
        for page in pages {
            ensure!(
                !page.is_empty() && page.len() < 8192,
                "Invalid AO5 page size"
            );
            let mono: &mut packed::Mono = frame.as_mut_slice().try_into().unwrap();
            packed::render_text(mono, &page);
            out.write_all(&packed::sample(mono).to_le_bytes())?;
            out.write_all(&(page.len() as u16).to_le_bytes())?;
            out.write_all(page.as_bytes())?;
        }
        out.flush()?;
        return Ok(());
    }
    let load = start.elapsed();
    let turns = Instant::now();
    let mut digest = 0u64;
    let s = forward(&pages, |_, frame| {
        digest = digest.rotate_left(1) ^ packed::sample(frame)
    });
    let elapsed = turns.elapsed();
    println!(
        "chapters={} pages={} mode=smart slots=7 bpp=1 trace=forward cold",
        chapters.len(),
        pages.len()
    );
    println!(
        "turns={} hits={} ({:.2}%) renders={} predictions={} used={} wasted={}",
        s.turns,
        s.hits,
        100. * f64::from(s.hits) / f64::from(s.turns),
        s.renders,
        s.predicted,
        s.used,
        s.wasted
    );
    println!(
        "import_and_layout={load:.3?} render_and_sample={elapsed:.3?} total={:.3?} digest={digest:016x}",
        start.elapsed()
    );
    println!(
        "Archived QEMU Smart/7/1bpp (warm): forward 240/240, mixed 228/240. Different traces and clocks."
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn crossing_matches_plain_text_and_uncached_frames() -> Result<()> {
        let samples = Path::new(env!("CARGO_MANIFEST_DIR")).join("../samples");
        let chapters = extract(&samples.join("The-Crossing.epub"))?;
        let expected = include_str!("../../samples/The-Crossing.txt")
            .trim()
            .split("\n\n\n")
            .map(|s| &s[4..])
            .collect::<Vec<_>>(); // Plain-text edition numbers the headings.
        assert_eq!(chapters.len(), 8);
        assert_eq!(chapters, expected);
        let pages = paginate(&chapters);
        let mut expected = vec![0; packed::LEN];
        let mut first = Vec::new();
        let s = forward(&pages, |page, frame| {
            packed::render_text(
                expected.as_mut_slice().try_into().unwrap(),
                &pages[page as usize - 1],
            );
            assert!(frame[..] == expected[..]);
            if page == 1 {
                first.extend_from_slice(frame);
            }
            if page == 2 {
                assert!(frame[..] != first[..]);
            }
        });
        assert_eq!(s.turns as usize, pages.len());
        assert_eq!(s.renders, s.turns);
        assert_eq!(s.predicted, s.turns - 1);
        assert_eq!(s.hits, s.used);
        assert!(s.hits * 100 >= 85 * s.turns);
        Ok(())
    }

    #[test]
    fn xhtml_text_only() {
        let doc = r#"<html><head><title>skip</title></head><body>
        <nav>skip</nav><p>In<em>k</em> &amp; <a href="https://example.com">paper</a>.</p>
        <style>skip</style><script>skip</script><div hidden="">skip</div>
        <p>hello<br/>world</p></body></html>"#;
        assert_eq!(chapter(doc).unwrap(), "Ink & paper.\n\nhello\n\nworld");
        assert!(chapter("<html/>").is_err());
        assert!(chapter("<broken>").is_err());
    }

    #[test]
    fn html_declaration_without_entities() {
        let html = "<html><body><p>Visible</p></body></html>";
        assert_eq!(
            chapter(&format!("<?xml version=\"1.0\"?><!DOCTYPE html>{html}")).unwrap(),
            "Visible"
        );
        assert!(chapter(&format!("<!DOCTYPE html SYSTEM 'file.dtd'>{html}")).is_err());
        assert!(chapter(&format!("<!DOCTYPE html [<!ENTITY e 'text'>]>{html}")).is_err());
    }

    #[test]
    fn wraps_long_scalars_and_turns_pages() {
        let word = "é".repeat(TEXT_COLS * TEXT_ROWS + 1);
        let pages = paginate(std::slice::from_ref(&word));
        assert_eq!(pages.len(), 2);
        assert_eq!(pages[0].lines().count(), TEXT_ROWS);
        assert_eq!(pages[1], "é");
        assert_eq!(pages.concat().replace('\n', ""), word);
        assert_eq!(
            paginate(&["a".repeat(TEXT_COLS - 1) + " bc"])[0]
                .lines()
                .last(),
            Some("bc")
        );
    }
}
