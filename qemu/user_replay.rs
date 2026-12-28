//! Test harness. Replay an independently extracted sequence of sectors
//! through the exact ROM reader without access to any backing device.
mod user_ext4;

use std::io::{Read, Write};

fn main() {
    let mut input = std::io::stdin().lock();
    let mut word = [0; 4];
    input.read_exact(&mut word).unwrap();
    let len = u32::from_le_bytes(word) as usize;
    assert!(len <= 19 << 20);
    let mut output = vec![0xa5; len];
    let accepted = user_ext4::load(
        |sector| {
            input.read_exact(&mut word).ok()?;
            assert_eq!(u32::from_le_bytes(word), sector);
            let mut data = [0; 512];
            input.read_exact(&mut data).ok()?;
            Some(data)
        },
        &mut output,
    );
    assert_eq!(input.read(&mut word).unwrap(), 0);
    if accepted {
        std::io::stdout().lock().write_all(&output).unwrap();
    } else {
        assert!(output.iter().all(|&x| x == 0));
        std::process::exit(2);
    }
}
