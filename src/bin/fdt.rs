//! Allocation-free FDT v17 walker shared by the QEMU ROM and kernel.
pub fn word(data: &[u8], pos: usize) -> Option<usize> {
    Some(u32::from_be_bytes(data.get(pos..)?.get(..4)?.try_into().ok()?) as usize)
}

// Both the AO5 tree and dtc's emulator FIT use ordered, aligned v17 sections.
// Only declared lengths participate in parsing. The saved tree has nonzero
// slack after the string table, and some property values have nonzero padding.
pub fn reservations(data: &[u8], mut region: impl FnMut(u64, u64) -> Option<()>) -> Option<()> {
    let start = word(data, 16)?;
    let structure = word(data, 8)?;
    let strings = word(data, 12)?;
    let length = word(data, 36)?;
    let end = structure.checked_add(length)?;
    if word(data, 0)? != 0xd00dfeed
        || word(data, 4)? != data.len()
        || word(data, 20)? != 17
        || word(data, 24)? != 16
        || !start.is_multiple_of(8)
        || !structure.is_multiple_of(4)
        || !length.is_multiple_of(4)
        || length < 16
        || strings.checked_add(word(data, 32)?)? > data.len()
        || data.get(40..start)?.iter().any(|&v| v != 0)
        || data.get(end..strings)?.iter().any(|&v| v != 0)
    {
        return None;
    }
    let mut map = data.get(start..structure)?;
    while let Some((pair, rest)) = map.split_first_chunk::<16>() {
        let base = u64::from_be_bytes(pair[..8].try_into().ok()?);
        let size = u64::from_be_bytes(pair[8..].try_into().ok()?);
        if base == 0 && size == 0 {
            return rest.iter().all(|&v| v == 0).then_some(());
        }
        if size == 0 {
            return None;
        }
        region(base, base.checked_add(size)?)?;
        map = rest;
    }
    None
}

// The capture has names longer than 31 bytes. Bound each scan independently
// of the table size, including dtc's legal suffix-sharing property offsets.
fn name(data: &[u8]) -> Option<&[u8]> {
    data.get(..data.iter().take(65).position(|&v| v == 0)?)
}

fn valid_name(bytes: &[u8], property: bool) -> bool {
    if bytes.is_empty() || matches!(bytes, b"." | b"..") {
        return false;
    }
    let mut parts = bytes.splitn(2, |&c| c == b'@');
    let base = parts.next().unwrap_or_default();
    if !(property || bytes[0].is_ascii_alphabetic() || bytes[0] == b'_') {
        return false;
    }
    if let Some(unit) = parts.next() {
        // The board's unit addresses are comma-separated bus identifiers.
        if property
            || !unit
                .split(|&c| c == b',')
                .all(|field| !field.is_empty() && field.iter().all(u8::is_ascii_alphanumeric))
        {
            return false;
        }
    }
    base.iter().all(|&c| {
        c.is_ascii_alphanumeric() || b",._+-".contains(&c) || property && matches!(c, b'#' | b'?')
    })
}

fn valid_strings(key: &[u8], value: &[u8]) -> bool {
    let list = key == b"compatible" || key.ends_with(b"-names");
    if !list && !matches!(key, b"status" | b"device_type" | b"model" | b"name") {
        return true; // Other properties can contain arbitrary binary data.
    }
    let Some(body) = value.strip_suffix(&[0]) else {
        return false;
    };
    (list || !body.contains(&0))
        && body
            .split(|&c| c == 0)
            .all(|s| !s.is_empty() && s.iter().all(|&c| c.is_ascii_graphic() || c == b' '))
}

#[derive(Clone, Copy, Default)]
struct Node {
    parent_len: u16,
    first: u16,
    children: bool,
}

// Only retain offsets for siblings on the open path. The maximum live count
// on AO5 is 322, including the large __symbols__ node. Compare complete names
// including their terminator, so two strings with distinct offsets can match.
struct Names {
    offsets: [u32; 384],
    used: usize,
}

impl Names {
    fn insert(&mut self, node: Node, table: &[u8], offset: usize, len: usize) -> Option<()> {
        let needle = table.get(offset..)?.get(..=len)?;
        for &old in self.offsets.get(node.first as usize..self.used)? {
            if table.get(old as usize..)?.starts_with(needle) {
                return None;
            }
        }
        *self.offsets.get_mut(self.used)? = offset.try_into().ok()?;
        self.used += 1;
        Some(())
    }
}

pub enum Event<'a> {
    Enter,
    Property(&'a [u8], &'a [u8]),
    Exit,
}

/// Root has path b"". Both Enter and Exit see the full current path, even for
/// empty nodes. Accept accumulated results only if the entire walk succeeds.
pub fn events<'a>(
    data: &'a [u8],
    mut visit: impl FnMut(&[u8], Event<'a>) -> Option<()>,
) -> Option<()> {
    reservations(data, |_, _| Some(()))?;
    let strings = data.get(word(data, 12)?..)?.get(..word(data, 32)?)?;
    let tokens = data.get(word(data, 8)?..)?.get(..word(data, 36)?)?;
    if !strings.is_empty() && strings.last() != Some(&0) {
        return None;
    }
    let mut path = [0u8; 256];
    let mut stack = [Node::default(); 32];
    let mut names = Names {
        offsets: [0; 384],
        used: 0,
    };
    let (mut pos, mut depth, mut end) = (0, 0, 0);
    let mut root = false;
    while pos < tokens.len() {
        let token = word(tokens, pos)?;
        pos += 4;
        match token {
            1 => {
                let part = name(tokens.get(pos..)?)?;
                let parent_len = end;
                if depth > 0 {
                    let parent = &mut stack[depth - 1];
                    if !parent.children {
                        // Properties must precede children. Recycle those offsets
                        // for node names, which use the other string source.
                        parent.children = true;
                        names.used = parent.first as usize;
                    }
                    if !valid_name(part, false) {
                        return None;
                    }
                    names.insert(*parent, tokens, pos, part.len())?;
                    *path.get_mut(end)? = b'/';
                    end += 1;
                } else if root || !part.is_empty() {
                    return None;
                }
                root = true;
                *stack.get_mut(depth)? = Node {
                    parent_len: parent_len as u16,
                    first: names.used as u16,
                    children: false,
                };
                path.get_mut(end..end + part.len())?.copy_from_slice(part);
                end += part.len();
                depth += 1;
                let next = pos + ((part.len() + 4) & !3);
                if tokens.get(pos + part.len()..next)?.iter().any(|&c| c != 0) {
                    return None;
                }
                pos = next;
                visit(&path[..end], Event::Enter)?;
            }
            2 if depth > 0 => {
                visit(&path[..end], Event::Exit)?;
                depth -= 1;
                names.used = stack[depth].first as usize;
                end = stack[depth].parent_len as usize;
            }
            3 if depth > 0 && !stack[depth - 1].children => {
                let size = word(tokens, pos)?;
                let offset = word(tokens, pos + 4)?;
                let key = name(strings.get(offset..)?)?;
                if !valid_name(key, true) {
                    return None;
                }
                names.insert(stack[depth - 1], strings, offset, key.len())?;
                pos += 8;
                let value = tokens.get(pos..)?.get(..size)?;
                if !valid_strings(key, value) {
                    return None;
                }
                pos += (size + 3) & !3;
                visit(&path[..end], Event::Property(key, value))?;
            }
            4 => (),
            9 if root && depth == 0 && pos == tokens.len() => return Some(()),
            _ => return None,
        }
    }
    None
}

// The QEMU ROM needs only properties from its outer FIT image.
#[allow(dead_code)]
pub fn walk<'a>(
    data: &'a [u8],
    mut property: impl FnMut(&[u8], &[u8], &'a [u8]) -> Option<()>,
) -> Option<()> {
    events(data, |path, event| match event {
        Event::Property(key, value) => property(path, key, value),
        Event::Enter | Event::Exit => Some(()),
    })
}
