//! Fixed AO5 simulator memory contract. Match qemu/ram_map.py before enabling
//! translation, including reservations outside the regions our guest uses.

use super::super::fdt::{self, Event};

const DTB: u64 = 0x4400_0000;
const DTB_LIMIT: u64 = 0x4408_0000;
const INITRD_END: u64 = 0x4432_6600;
const MEMORY: &[u8] = b"/memory@40000000";
const RESERVED: &[u8] = b"/reserved-memory";

// The RAM reg and pipeline reg are also checked by the device resource table.
const PROPERTIES: &[(&[u8], &[u8], &[u8])] = &[
    (b"", b"#address-cells", &2u32.to_be_bytes()),
    (b"", b"#size-cells", &2u32.to_be_bytes()),
    (RESERVED, b"#address-cells", &2u32.to_be_bytes()),
    (RESERVED, b"#size-cells", &2u32.to_be_bytes()),
    (RESERVED, b"ranges", b""),
    (MEMORY, b"device_type", b"memory\0"),
    (b"/chosen", b"linux,initrd-start", &DTB_LIMIT.to_be_bytes()),
    (b"/chosen", b"linux,initrd-end", &INITRD_END.to_be_bytes()),
];

// Half-open ranges. QEMU exposes only the four RAM aliases below.
const BANKS: &[(u32, u32)] = &[
    (0x40000000, 0x43000000),
    (0x43500000, 0x44600000),
    (0x45600000, 0x5f000000),
    (0x5f400000, 0x80000000),
];
const STATIC: &[(&[u8], u32, u32)] = &[
    (b"atf-reserved-memory@43000000", 0x43000000, 0x43030000),
    (b"optee-reserved-memory@43030000", 0x43030000, 0x43400000),
    (b"optee-shared-memory@43400000", 0x43400000, 0x43500000),
    (
        b"ram_console-reserved-memory@44400000",
        0x44400000,
        0x4440c000,
    ),
    (b"atf-aee-reserved-memory", 0x4440c000, 0x44410000),
    (b"ramoops@44410000", 0x44410000, 0x444f0000),
    (
        b"minirdump-reserved-memory@444f0000",
        0x444f0000,
        0x44500000,
    ),
    (
        b"kedump_buffer-reserved-memory@44500000",
        0x44500000,
        0x44600000,
    ),
    (b"pipeline_region", 0x44600000, 0x45600000),
    (b"consys-reserve-memory", 0x5f000000, 0x5f400000),
];

// A fixed 1 KiB range table bounds both stack usage and overlap checks.
// The saved AO5 map needs 11 entries including the initrd.
struct Map {
    ranges: [(u32, u32); 128],
    used: usize,
    matched: u16,
}

impl Map {
    fn insert(&mut self, base: u64, limit: u64) -> Option<(u32, u32)> {
        if base < 0x40000000
            || base >= limit
            || limit > 0x80000000
            || super::overlaps_guest(base, limit)
        {
            return None;
        }
        let (a, b) = (base as u32, limit as u32);
        if self.ranges[..self.used]
            .iter()
            .any(|&(lo, hi)| a < hi && lo < b)
        {
            return None;
        }
        *self.ranges.get_mut(self.used)? = (a, b);
        self.used += 1;
        Some((a, b))
    }

    fn header(&mut self, data: &[u8]) -> Option<()> {
        let mut tree = false;
        let mut initrd = false;
        fdt::reservations(data, |base, limit| {
            if base == DTB {
                // The saved DTB has a 128-byte shortfall. Reserve the entire
                // slot in overlaps_guest even for this exact observed pair.
                let len = data.len() as u64;
                if tree
                    || limit > DTB_LIMIT
                    || (limit < DTB + len && (limit - DTB, len) != (0x15000, 0x15080))
                {
                    return None;
                }
                tree = true;
            } else {
                self.insert(base, limit)?;
                initrd |= (base, limit) == (DTB_LIMIT, INITRD_END);
            }
            Some(())
        })?;
        (tree && initrd).then_some(())
    }

    fn child(&mut self, name: &[u8], reg: &[u8], no_map: bool) -> Option<()> {
        if reg.is_empty() || !reg.len().is_multiple_of(16) {
            return None;
        }
        let fixed = STATIC.iter().position(|&(key, _, _)| key == name);
        for chunk in reg.chunks_exact(16) {
            let base = u64::from_be_bytes(chunk[..8].try_into().ok()?);
            let size = u64::from_be_bytes(chunk[8..].try_into().ok()?);
            let (a, b) = self.insert(base, base.checked_add(size)?)?;
            if let Some(i) = fixed {
                if self.matched & (1 << i) != 0 || (a, b) != (STATIC[i].1, STATIC[i].2) {
                    return None;
                }
                self.matched |= 1 << i;
            }
            if no_map == BANKS.iter().any(|&(lo, hi)| lo <= a && b <= hi) {
                return None;
            }
        }
        Some(())
    }
}

pub(super) fn validate(
    data: &[u8],
    mut enter: impl FnMut(&[u8]) -> Option<()>,
    mut property: impl FnMut(&[u8], &[u8], &[u8]) -> Option<()>,
) -> Option<()> {
    if !(40..=0x80000).contains(&data.len()) {
        return None;
    }
    let mut map = Map {
        ranges: [(0, 0); 128],
        used: 0,
        matched: 0,
    };
    map.header(data)?;
    let mut seen = 0u16;
    // Nested reservations are rejected, so only one reg can be pending.
    let mut reg = None;
    let mut no_map = false;
    fdt::events(data, |path, event| {
        let child = path.strip_prefix(b"/reserved-memory/");
        match event {
            Event::Enter => {
                enter(path)?;
                if (path.starts_with(b"/memory@") && path != MEMORY)
                    || path == b"/memory"
                    || path.starts_with(b"/chosen@")
                    || path.starts_with(b"/reserved-memory@")
                    || child.is_some_and(|name| name.contains(&b'/'))
                {
                    return None;
                }
            }
            Event::Property(key, value) => {
                if (key == b"device_type" && value == b"memory\0" && path != MEMORY)
                    || (path == MEMORY && key == b"linux,usable-memory")
                    || (path == b"/chosen" && key == b"linux,usable-memory-range")
                    || ((path == MEMORY || path == RESERVED || child.is_some())
                        && key == b"status"
                        && value != b"okay\0")
                {
                    return None;
                }
                if child.is_some() {
                    match key {
                        b"reg" => reg = Some(value),
                        b"no-map" if value.is_empty() => no_map = true,
                        b"no-map" | b"size" | b"alloc-ranges" | b"alignment" | b"reusable" => {
                            return None;
                        }
                        _ => (),
                    }
                }
                for (i, &(node, prop, expected)) in PROPERTIES.iter().enumerate() {
                    if path == node && key == prop {
                        if value != expected {
                            return None;
                        }
                        seen |= 1 << i;
                    }
                }
                property(path, key, value)?;
            }
            Event::Exit => {
                if let Some(name) = child {
                    map.child(name, reg.take()?, no_map)?;
                    no_map = false;
                }
            }
        }
        Some(())
    })?;
    (seen == (1 << PROPERTIES.len()) - 1 && map.matched == (1 << STATIC.len()) - 1).then_some(())
}
