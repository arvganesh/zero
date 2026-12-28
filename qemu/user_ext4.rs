//! Read only the synthetic AO5 fixture's /ZERO.BIN. All sector numbers are
//! relative to the **filesystem** after the 8 KiB prefix. This narrow reader
//! does not establish the actual device's superblock or allocation features.
//! The caller checks GPT, capacity, and the complete reconstructed file CRC.

const BLOCK: usize = 4096;
const SECTORS: u32 = 8;
const FS_BLOCKS: u32 = 23_879_631 / SECTORS;
const GROUP_BLOCKS: u32 = 32_768;
const GROUP_INODES: u32 = 368;
const GROUPS: u32 = FS_BLOCKS.div_ceil(GROUP_BLOCKS);
const INODES: u32 = GROUP_INODES * GROUPS;
// Without flex_bg each group has 2 bitmaps and 23 inode-table blocks.
// Ten groups have a superblock and a single block of group descriptors.
const OVERHEAD: u32 = 25 * GROUPS + 20;
const MAX_BLOCKS: usize = (19 << 20) / BLOCK;
const DATA: u32 = 32; // 27 is root, 28..32 are lost+found
const END: u32 = DATA + MAX_BLOCKS as u32 + 4; // at most four leaf blocks
type Sector = [u8; 512];
type Read<'a> = &'a mut dyn FnMut(u32) -> Option<Sector>;

fn u16_at(buf: &[u8], offset: usize) -> u16 {
    u16::from_le_bytes([buf[offset], buf[offset + 1]])
}

fn u32_at(buf: &[u8], offset: usize) -> u32 {
    u32::from_le_bytes(buf[offset..offset + 4].try_into().unwrap())
}

fn read_block(read: Read<'_>, block: u32, output: &mut [u8]) -> Option<()> {
    if block >= END || output.len() != BLOCK {
        return None;
    }
    for (i, sector) in output.chunks_exact_mut(512).enumerate() {
        sector.copy_from_slice(&read(block * SECTORS + i as u32)?);
    }
    Some(())
}

fn geometry(read: Read<'_>) -> Option<u32> {
    let s = read(2)?;
    let tail = read(3)?;
    // Revision 1, clean Linux ext4, 4 KiB blocks, 256-byte inodes.
    // Exact feature masks include extents and file types. No journal
    // replay, indexed directories, inline data or 64-bit descriptors.
    if u32_at(&s, 0) != INODES
        || u32_at(&s, 4) != FS_BLOCKS
        || u32_at(&s, 8) != 0
        || u32_at(&s, 16) != INODES - 12
        || u32_at(&s, 20) != 0
        || u32_at(&s, 24) != 2
        || u32_at(&s, 28) != 2
        || u32_at(&s, 32) != GROUP_BLOCKS
        || u32_at(&s, 36) != GROUP_BLOCKS
        || u32_at(&s, 40) != GROUP_INODES
        || u16_at(&s, 56) != 0xef53
        || u16_at(&s, 58) != 1
        || u32_at(&s, 72) != 0
        || u32_at(&s, 76) != 1
        || u32_at(&s, 84) != 11
        || u16_at(&s, 88) != 256
        || u16_at(&s, 90) != 0
        || u32_at(&s, 92) != 0
        || u32_at(&s, 96) != 0x42
        || u32_at(&s, 100) != 3
        || u16_at(&s, 206) != 0
        || s[208..236] != [0; 28]
        || u16_at(&s, 254) != 0
        || s[336..348] != [0; 12]
        || u32_at(&s, 404) != 0
        || u32_at(&tail, 72) != OVERHEAD
    {
        return None;
    }
    let d = read(8)?;
    let used = GROUP_BLOCKS.checked_sub(u32::from(u16_at(&d, 12)))?;
    if !(DATA + 1..=END).contains(&used)
        || u32_at(&s, 12) != FS_BLOCKS - OVERHEAD - 5 - (used - DATA)
        || u32_at(&d, 0) != 2
        || u32_at(&d, 4) != 3
        || u32_at(&d, 8) != 4
        || u16_at(&d, 14) != GROUP_INODES as u16 - 12
        || u16_at(&d, 16) != 2
        || u16_at(&d, 18) != 0
    {
        return None;
    }
    Some(used - DATA)
}

fn inode(i: &[u8], directory: bool, length: usize) -> bool {
    u16_at(i, 0) & 0xf000 == if directory { 0x4000 } else { 0x8000 }
        && u32_at(i, 4) as usize == length
        && u32_at(i, 20) == 0 // deletion time
        && u16_at(i, 26) == if directory { 3 } else { 1 }
        && u32_at(i, 32) == 0x80000 // EXTENTS only
        && i[104..120] == [0; 16] // external ACL, size high, fragment, block and ACL high
}

fn root(read: Read<'_>) -> Option<()> {
    let bits = read(24)?;
    // Inodes 1..12 allocated in group zero. Remaining inode bitmap
    // padding, beyond actual inodes, has no bearing on this check.
    if bits[..2] != [0xff, 0x0f] || bits[2..46] != [0; 44] {
        return None;
    }
    let sector = read(32)?;
    let dir = &sector[256..]; // inode 2
    if !inode(dir, true, BLOCK)
        || u32_at(dir, 28) != 8
        || dir[40..52] != [10, 243, 1, 0, 4, 0, 0, 0, 0, 0, 0, 0]
        || dir[52..64] != [0, 0, 0, 0, 1, 0, 0, 0, 27, 0, 0, 0]
    {
        return None;
    }
    let mut page = [0; BLOCK];
    read_block(read, 27, &mut page)?;
    // The generated root has exactly four entries. Never take an offset,
    // name length or inode number from the directory to select a read.
    for (start, end, number, kind, name) in [
        (0, 12, 2, 2, &b"."[..]),
        (12, 24, 2, 2, b".."),
        (24, 44, 11, 2, b"lost+found"),
        (44, BLOCK, 12, 1, b"ZERO.BIN"),
    ] {
        let entry = &page[start..end];
        if u32_at(entry, 0) != number
            || usize::from(u16_at(entry, 4)) != entry.len()
            || usize::from(entry[6]) != name.len()
            || entry[7] != kind
            || &entry[8..8 + name.len()] != name
            || entry[8 + name.len()..].iter().any(|&b| b != 0)
        {
            return None;
        }
    }
    Some(())
}

fn entries(node: &[u8], depth: u16) -> Option<&[u8]> {
    let count = usize::from(u16_at(node, 2));
    let capacity = (node.len() - 12) / 12;
    if u16_at(node, 0) != 0xf30a
        || !(1..=capacity).contains(&count)
        || usize::from(u16_at(node, 4)) != capacity
        || u16_at(node, 6) != depth
        || u32_at(node, 8) != 0
    {
        return None;
    }
    Some(&node[12..12 + 12 * count])
}

struct Plan<'a> {
    blocks: &'a mut [u16],
    allocated: [u8; BLOCK],
    logical_end: usize,
    claimed: u32,
}

impl Plan<'_> {
    // Claim each allocated physical block once, including tree nodes.
    // Metadata, free blocks and physical aliases are never payload.
    fn claim(&mut self, block: u32) -> Option<()> {
        if !(DATA..END).contains(&block) {
            return None;
        }
        let byte = &mut self.allocated[block as usize / 8];
        let bit = 1 << (block % 8);
        if *byte & bit == 0 {
            return None;
        }
        *byte &= !bit;
        self.claimed += 1;
        Some(())
    }

    fn leaf(&mut self, records: &[u8]) -> Option<()> {
        for record in records.chunks_exact(12) {
            let logical = u32_at(record, 0) as usize;
            let count = usize::from(u16_at(record, 4));
            let physical = u32_at(record, 8);
            let end = logical.checked_add(count)?;
            // Length bit 15 denotes unwritten or oversized extents. The
            // entire generated file is shorter than 0x8000 blocks.
            if count == 0
                || logical < self.logical_end
                || end > self.blocks.len()
                || u16_at(record, 6) != 0
                || physical.checked_add(count as u32)? > END
            {
                return None;
            }
            for n in 0..count {
                let block = physical + n as u32;
                self.claim(block)?;
                self.blocks[logical + n] = block as u16;
            }
            self.logical_end = end;
        }
        Some(())
    }

    fn tree(&mut self, read: Read<'_>, node: &[u8]) -> Option<()> {
        match u16_at(node, 6) {
            0 => self.leaf(entries(node, 0)?),
            1 => {
                let indexes = entries(node, 1)?;
                for record in indexes.chunks_exact(12) {
                    if u32_at(record, 8) != 0 {
                        return None;
                    }
                    self.claim(u32_at(record, 4))?;
                }
                let mut page = [0; BLOCK];
                for record in indexes.chunks_exact(12) {
                    read_block(read, u32_at(record, 4), &mut page)?;
                    let leaf = entries(&page, 0)?;
                    if u32_at(record, 0) != u32_at(leaf, 0) {
                        return None;
                    }
                    self.leaf(leaf)?;
                }
                Some(())
            }
            _ => None,
        }
    }
}

fn inspect(read: Read<'_>, output: &mut [u8]) -> Option<()> {
    if !((3 << 20) + 12288..=MAX_BLOCKS * BLOCK).contains(&output.len())
        || output.len() % (2 * BLOCK) != BLOCK
    {
        return None;
    }
    let count = geometry(read)?;
    let mut mapping = [0; MAX_BLOCKS];
    let mut plan = Plan {
        blocks: &mut mapping[..output.len() / BLOCK],
        allocated: [0; BLOCK],
        logical_end: 0,
        claimed: 0,
    };
    read_block(read, 2, &mut plan.allocated)?;
    if plan.allocated[..4] != [255; 4] {
        return None;
    }
    plan.allocated[..4].fill(0);
    root(read)?;
    let sector = read(37)?;
    let file = &sector[256..]; // inode 12
    if !inode(file, false, output.len()) || u32_at(file, 28) != count * SECTORS {
        return None;
    }
    plan.tree(read, &file[40..100])?;
    if plan.claimed != count || plan.allocated.iter().any(|&b| b != 0) {
        return None;
    }
    // Expect an initialized ARM32 entry block, the shelf header after
    // the 3 MiB image and the record terminator in the very last block.
    // Other sparse regions are permitted, subject to the caller's CRC.
    for block in [0x8000 / BLOCK, (3 << 20) / BLOCK, plan.blocks.len() - 1] {
        if plan.blocks[block] == 0 {
            return None;
        }
    }
    // The whole map has passed validation. Holes never issue a read.
    for (&block, page) in plan.blocks.iter().zip(output.chunks_exact_mut(BLOCK)) {
        if block == 0 {
            page.fill(0);
        } else {
            read_block(read, u32::from(block), page)?;
        }
    }
    Some(())
}

/// Reconstruct a fixed-size file into caller-owned storage. On any failure
/// erase even an incomplete result. Only sectors relative to ext4 are read.
pub fn load(mut read: impl FnMut(u32) -> Option<[u8; 512]>, output: &mut [u8]) -> bool {
    if inspect(&mut read, output).is_some() {
        true
    } else {
        output.fill(0);
        false
    }
}

#[cfg(test)]
#[path = "user_ext4_tests.rs"]
mod tests;
