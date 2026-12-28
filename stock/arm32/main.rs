//! Linux user process. No device files or kernel services specific to InkLab.
use flate2::{Compression, write::ZlibEncoder};
use inklab::{HEIGHT, WIDTH, packed};
use std::{env, error::Error, fs::File, io::Write, path::Path, process::Command};

type Result<T> = std::result::Result<T, Box<dyn Error>>;
const BOOK: &[u8] = include_bytes!(env!("INKLAB_PAGES"));

fn chunk(out: &mut Vec<u8>, kind: &[u8; 4], data: &[u8]) {
    out.extend((data.len() as u32).to_be_bytes());
    let start = out.len();
    out.extend(kind);
    out.extend(data);
    out.extend(crc32fast::hash(&out[start..]).to_be_bytes());
}

fn png(page: &packed::Mono) -> Result<Vec<u8>> {
    let mut out = b"\x89PNG\r\n\x1a\n".to_vec();
    let mut header = (WIDTH as u32).to_be_bytes().to_vec();
    header.extend((HEIGHT as u32).to_be_bytes());
    header.extend([1, 0, 0, 0, 0]); // 1-bit grayscale, MSB first
    chunk(&mut out, b"IHDR", &header);
    let mut encoder = ZlibEncoder::new(Vec::new(), Compression::fast());
    for row in page.chunks_exact(WIDTH / 8) {
        encoder.write_all(&[0])?;
        encoder.write_all(row)?;
    }
    chunk(&mut out, b"IDAT", &encoder.finish()?);
    chunk(&mut out, b"IEND", &[]);
    Ok(out)
}

fn check(mut book: &[u8], wanted: usize) -> Result<Option<Vec<u8>>> {
    let mut storage = vec![0; packed::LEN];
    let frame: &mut packed::Mono = storage.as_mut_slice().try_into()?;
    let mut count = 0;
    let mut image = None;
    while !book.is_empty() {
        let (header, rest) = book.split_at_checked(10).ok_or("short page header")?;
        let expected = u64::from_le_bytes(header[..8].try_into()?);
        let len = u16::from_le_bytes(header[8..].try_into()?) as usize;
        let (text, next) = rest.split_at_checked(len).ok_or("short page")?;
        if len == 0 || len >= 8192 {
            return Err("invalid page length".into());
        }
        book = next;
        count += 1;
        packed::render_text(frame, std::str::from_utf8(text)?);
        let actual = packed::sample(frame);
        if actual != expected {
            return Err(format!("page {count} signature mismatch").into());
        }
        println!("PAGE {count} {actual:016x}");
        if count == wanted {
            image = Some(png(frame)?);
        }
    }
    if count == 0 || wanted > count {
        return Err("page outside book".into());
    }
    println!("PASS pages={count} size={WIDTH}x{HEIGHT}");
    Ok(image)
}

fn main() -> Result<()> {
    let args: Vec<_> = env::args().skip(1).collect();
    match args.as_slice() {
        [] => {
            check(BOOK, 0)?;
        }
        [mode, page, name] if mode == "--png" || mode == "--show" => {
            let display = mode == "--show";
            let path = Path::new(name);
            if !path.is_absolute() || path.extension().is_none_or(|ext| ext != "png") {
                return Err("provide a new absolute path ending in .png".into());
            }
            let eips = "/usr/sbin/eips";
            if display && !Path::new(eips).is_file() {
                return Err("stock eips unavailable, use --png".into());
            }
            let data = check(BOOK, page.parse()?)?.ok_or("pages start at 1")?;
            let mut file = File::create_new(path)?;
            file.write_all(&data)?;
            file.flush()?;
            drop(file);
            if display && !Command::new(eips).arg("-g").arg(path).status()?.success() {
                return Err("eips failed".into());
            }
        }
        _ => return Err("usage: inklab-stock [--png|--show PAGE /new/file.png]".into()),
    }
    println!("DONE stock");
    // Linux panics when its init process exits. The isolated QEMU smoke
    // test uses this binary as init and stops the VM from the host.
    if std::process::id() == 1 && Path::new("/.inklab-guest").is_file() {
        loop {
            std::thread::park();
        }
    }
    Ok(())
}

#[test]
fn bad_signature() {
    let mut book = BOOK.to_vec();
    book[0] ^= 1;
    assert!(check(&book, 0).is_err());
    assert!(check(&BOOK[..BOOK.len() - 1], 0).is_err());
}
