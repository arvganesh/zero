use inklab::{HEIGHT, Page, SIZE, WIDTH, render};
use std::io::{self, Write};

fn main() -> io::Result<()> {
    let mut pixels = vec![0u8; SIZE];
    let frame: &mut Page = pixels.as_mut_slice().try_into().expect("fixed page size");
    render(frame, 0);
    let mut out = io::stdout().lock();
    write!(out, "P5\n{WIDTH} {HEIGHT}\n255\n")?;
    out.write_all(frame)
}
