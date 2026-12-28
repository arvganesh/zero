// Keep the measured reference guest sources intact. The local adapter lends
// the current frame to the direct consumer without aliasing a mutable borrow.
use std::{env, fs, path::PathBuf};
fn main() {
    println!("cargo:rerun-if-changed=../src/bench.rs");
    println!("cargo:rerun-if-changed=../kernel.ld");
    let mut source = fs::read_to_string("../src/bench.rs").expect("shared bench source");
    for (old, new) in [
        (
            "fn submit(&mut self, ticket: u8) -> u64;",
            "fn submit(&mut self, ticket: u8) -> u64; fn submit_with_frame(&mut self, ticket:u8, _frames:&Frames) -> u64 { self.submit(ticket) }",
        ),
        (
            "d.submit(c.ticket(turn.slot))",
            "d.submit_with_frame(c.ticket(turn.slot),frames)",
        ),
        ("d.submit(PING)", "d.submit_with_frame(PING,frames)"),
    ] {
        assert_eq!(
            source.matches(old).count(),
            1,
            "benchmark changed, review adapter: {old}"
        );
        source = source.replacen(old, new, 1);
    }
    let output = PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("direct.rs");
    fs::write(output, source.replacen("//!", "//", 1)).unwrap();
}
