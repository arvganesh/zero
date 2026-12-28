//! Host adapter. Only stdin and stdout are used.
use std::io::{self, Read, Write};
use zero_net::{MAX_CATALOG, transfer_catalog};

fn main() -> io::Result<()> {
    let mut input = Vec::with_capacity(MAX_CATALOG + 1);
    io::stdin()
        .lock()
        .take((MAX_CATALOG + 1) as u64)
        .read_to_end(&mut input)?;
    let mut output = [0; MAX_CATALOG];
    let receipt = transfer_catalog(&input, &mut output)
        .map_err(|err| io::Error::new(io::ErrorKind::InvalidData, format!("{err:?}")))?;
    io::stdout().lock().write_all(receipt.catalog.as_bytes())
}
