// A hand-built group zero. No files, captures or host utilities are used.
use super::*;

const FILE_BYTES: usize = 771 * BLOCK;
const SUPER: usize = 1024;
const DESC: usize = BLOCK;
const ROOT: usize = 4 * BLOCK + 256;
const DIR: usize = 27 * BLOCK;
const FILE: usize = 4 * BLOCK + 11 * 256;
const TREE: usize = FILE + 40;
const LEAF: usize = 36 * BLOCK;
const NEXT: usize = 37 * BLOCK;

fn put16(bytes: &mut [u8], offset: usize, value: u16) {
    bytes[offset..offset + 2].copy_from_slice(&value.to_le_bytes());
}

fn put32(bytes: &mut [u8], offset: usize, value: u32) {
    bytes[offset..offset + 4].copy_from_slice(&value.to_le_bytes());
}

fn fixture(indexed: bool) -> Vec<u8> {
    let mut bytes = vec![0; 38 * BLOCK];
    let allocated = if indexed { 6 } else { 4 };
    for (offset, value) in [
        (0, 33856),
        (4, 2984953),
        (12, 2984953 - 2320 - 5 - allocated),
        (16, 33844),
        (24, 2),
        (28, 2),
        (32, 32768),
        (36, 32768),
        (40, 368),
        (76, 1),
        (84, 11),
        (96, 0x42),
        (100, 3),
        (584, 2320),
    ] {
        put32(&mut bytes, SUPER + offset, value);
    }
    for (offset, value) in [(56, 0xef53), (58, 1), (88, 256)] {
        put16(&mut bytes, SUPER + offset, value);
    }
    for (offset, value) in [(0, 2), (4, 3), (8, 4)] {
        put32(&mut bytes, DESC + offset, value);
    }
    for (offset, value) in [(12, 32768 - 32 - allocated as u16), (14, 356), (16, 2)] {
        put16(&mut bytes, DESC + offset, value);
    }
    bytes[2 * BLOCK..2 * BLOCK + 4].fill(255);
    bytes[2 * BLOCK + 4] = (1 << allocated) - 1;
    put16(&mut bytes, 3 * BLOCK, 0xfff);
    for (base, kind, size, links, blocks) in [
        (ROOT, 0x41ed, 4096, 3, 8),
        (FILE, 0x81a4, FILE_BYTES, 1, allocated * 8),
    ] {
        put16(&mut bytes, base, kind);
        put32(&mut bytes, base + 4, size as u32);
        put16(&mut bytes, base + 26, links);
        put32(&mut bytes, base + 28, blocks);
        put32(&mut bytes, base + 32, 0x80000);
        put16(&mut bytes, base + 40, 0xf30a);
        put16(&mut bytes, base + 42, if base == ROOT { 1 } else { 2 });
        put16(&mut bytes, base + 44, 4);
    }
    put16(&mut bytes, ROOT + 56, 1);
    put32(&mut bytes, ROOT + 60, 27);
    for (offset, number, len, ty, name) in [
        (0, 2, 12, 2, &b"."[..]),
        (12, 2, 12, 2, b".."),
        (24, 11, 20, 2, b"lost+found"),
        (44, 12, 4052, 1, b"ZERO.BIN"),
    ] {
        let entry = &mut bytes[DIR + offset..];
        put32(entry, 0, number);
        put16(entry, 4, len);
        entry[6] = name.len() as u8;
        entry[7] = ty;
        entry[8..8 + name.len()].copy_from_slice(name);
    }
    put16(&mut bytes, TREE + 6, u16::from(indexed));
    for (i, logical, count, physical) in [(0, 8, 1, 32), (1, 768, 3, 33)] {
        let entry = TREE + 12 + i * 12;
        let data_offset = if indexed {
            let leaf = LEAF + i * BLOCK;
            put32(&mut bytes, entry, logical);
            put32(&mut bytes, entry + 4, (leaf / BLOCK) as u32);
            put16(&mut bytes, leaf, 0xf30a);
            put16(&mut bytes, leaf + 2, 1);
            put16(&mut bytes, leaf + 4, 340);
            leaf + 12
        } else {
            entry
        };
        put32(&mut bytes, data_offset, logical);
        put16(&mut bytes, data_offset + 4, count);
        put32(&mut bytes, data_offset + 8, physical);
    }
    for physical in 32..36 {
        bytes[physical * BLOCK..(physical + 1) * BLOCK].fill(physical as u8);
    }
    bytes
}

fn run(bytes: &[u8], indexed: bool, expected: bool) {
    let mut output = vec![0xa5; FILE_BYTES];
    let mut trace = Vec::new();
    let actual = load(
        |lba| {
            trace.push(lba);
            let start = lba as usize * 512;
            Some(bytes.get(start..start + 512)?.try_into().unwrap())
        },
        &mut output,
    );
    assert_eq!(actual, expected);
    if !expected {
        assert!(!trace.iter().any(|&x| (256..288).contains(&x)));
        assert!(output.iter().all(|&b| b == 0));
        return;
    }
    let mut order = vec![2, 3, 8];
    order.extend(16..25);
    order.push(32);
    order.extend(216..224);
    order.push(37);
    if indexed {
        order.extend(288..304);
    }
    order.extend(256..288);
    assert_eq!(trace, order);
    let mut reference = vec![0; FILE_BYTES];
    reference[8 * BLOCK..9 * BLOCK].fill(32);
    reference[768 * BLOCK..].copy_from_slice(&bytes[33 * BLOCK..36 * BLOCK]);
    assert!(output == reference);
}

#[test]
fn sparse_file_and_both_extent_depths() {
    for indexed in [false, true] {
        run(&fixture(indexed), indexed, true);
    }
}

#[test]
fn wrong_lengths_do_not_read_media() {
    for n in [
        0,
        BLOCK,
        FILE_BYTES - 1,
        FILE_BYTES - BLOCK,
        FILE_BYTES + BLOCK,
        (19 << 20) + BLOCK,
    ] {
        let mut output = vec![1; n];
        assert!(!load(
            |_| panic!("invalid length reached media"),
            &mut output
        ));
        assert!(output.iter().all(|&b| b == 0));
    }
}

#[test]
fn metadata_faults_stop_before_file_reads() {
    let mut disk = fixture(false);
    for at in [
        SUPER + 4,
        SUPER + 8,
        SUPER + 12,
        SUPER + 16,
        SUPER + 20,
        SUPER + 24,
        SUPER + 32,
        SUPER + 40,
        SUPER + 56,
        SUPER + 58,
        SUPER + 88,
        SUPER + 92,
        SUPER + 96,
        SUPER + 100,
        SUPER + 224,
        SUPER + 232,
        SUPER + 254,
        SUPER + 336,
        SUPER + 404,
        SUPER + 584,
        DESC,
        DESC + 4,
        DESC + 8,
        DESC + 12,
        DESC + 14,
        DESC + 16,
        DESC + 18,
        2 * BLOCK,
        2 * BLOCK + 4,
        3 * BLOCK + 1,
        ROOT + 4,
        ROOT + 28,
        ROOT + 32,
        ROOT + 60,
        DIR,
        DIR + 16,
        DIR + 30,
        DIR + 44,
        DIR + 48,
        DIR + 50,
        DIR + 51,
        DIR + 52,
        DIR + 60,
        DIR + 4095,
        FILE + 4,
        FILE + 20,
        FILE + 26,
        FILE + 28,
        FILE + 32,
        FILE + 104,
        FILE + 108,
        FILE + 116,
        TREE,
        TREE + 2,
        TREE + 4,
        TREE + 6,
        TREE + 8,
    ] {
        disk[at] ^= 1;
        run(&disk, false, false);
        disk[at] ^= 1;
    }
}

#[test]
fn no_physical_aliases_or_unwritten_blocks() {
    for (at, value) in [
        (FILE, 0xa1a4), // symlink
        (TREE + 12, u32::MAX),
        (TREE + 16, 0),
        (TREE + 16, 0x8001),
        (TREE + 16, 0x10001),
        (TREE + 20, 0),
        (TREE + 20, 27),
        (TREE + 20, 31),
        (TREE + 20, 36),
        (TREE + 20, END),
        (TREE + 20, u32::MAX),
        (TREE + 24, 8),
        (TREE + 24, 7),
        (TREE + 24, 769),
        (TREE + 28, 4),
        (TREE + 32, 32),
        (TREE + 32, END - 1),
        (TREE + 32, u32::MAX),
    ] {
        let mut disk = fixture(false);
        put32(&mut disk, at, value);
        run(&disk, false, false);
    }
}

#[test]
fn invalid_index_or_leaf_never_reaches_payload() {
    for (at, value) in [
        (TREE + 12, 0),
        (TREE + 16, 27),
        (TREE + 16, END),
        (TREE + 20, 1),
        (TREE + 28, 36),
        (LEAF + 4, 4),
        (LEAF + 4, 340 + 65536),
        (LEAF + 12, 9),
        (LEAF + 20, 36),
        (NEXT + 20, 32),
        (NEXT + 20, 37),
        (NEXT + 20, u32::MAX),
    ] {
        let mut disk = fixture(true);
        put32(&mut disk, at, value);
        run(&disk, true, false);
    }
    let mut disk = fixture(true);
    put16(&mut disk, NEXT + 2, 341);
    run(&disk, true, false);
}

#[test]
fn aborted_transfer_erases_partially_copied_data() {
    let disk = fixture(true);
    for stop in [
        2, 3, 8, 16, 23, 24, 32, 223, 37, 288, 303, 256, 257, 280, 287,
    ] {
        let mut last = None;
        let mut output = vec![0xcc; FILE_BYTES];
        assert!(!load(
            |lba| {
                last = Some(lba);
                if lba == stop {
                    return None;
                }
                let start = lba as usize * 512;
                Some(disk[start..start + 512].try_into().unwrap())
            },
            &mut output
        ));
        assert_eq!(last, Some(stop));
        assert!(output.iter().all(|&b| b == 0));
    }
}

#[test]
fn holes_in_required_blocks_are_rejected() {
    for logical in [7, 9] {
        let mut disk = fixture(false);
        put32(&mut disk, TREE + 12, logical);
        run(&disk, false, false);
    }
    // Shift the entire second extent left. Block 768 is present, but
    // the final sector of the shelf was never initialized.
    let mut disk = fixture(false);
    put32(&mut disk, TREE + 24, 767);
    run(&disk, false, false);
    // Split the second extent so only the shelf header is missing.
    let mut disk = fixture(false);
    put16(&mut disk, TREE + 2, 3);
    put32(&mut disk, TREE + 24, 767);
    put16(&mut disk, TREE + 28, 1);
    put32(&mut disk, TREE + 36, 769);
    put16(&mut disk, TREE + 40, 2);
    put32(&mut disk, TREE + 44, 34);
    run(&disk, false, false);
}
