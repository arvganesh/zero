//! Synthetic local controller. This example uses no radio or host Bluetooth API.
use zero_net::bluetooth::{READ_VERSION, VersionRequest};

fn main() {
    let mut request = VersionRequest::new(100);
    let response = match READ_VERSION {
        [1, 1, 16, 0] => [4, 14, 12, 1, 1, 16, 0, 9, 52, 18, 8, 2, 1, 120, 86],
        _ => panic!("unexpected command"),
    };
    for (tick, &byte) in response.iter().enumerate() {
        if let Some(version) = request.poll(tick as u64, Some(byte)).unwrap() {
            println!("Simulated controller {version:?}");
            return;
        }
    }
    panic!("incomplete response");
}
