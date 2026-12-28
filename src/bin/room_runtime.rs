//! Integer subset of Lua 5.1 bytecode for small, built-in reader extensions.
//! The reader task owns this VM. It has no allocator, pointers into the book,
//! native functions, mutable globals, or access to the privileged task.

const SLOTS: usize = 16;
const FUEL: usize = 128;

struct Program<'a> {
    slots: usize,
    constants: &'a [i32],
    code: &'a [u32],
}

#[derive(Debug, Eq, PartialEq)]
enum Fault {
    Unsupported,
    Operand,
    Overflow,
    NoReturn,
    Budget,
}

impl Program<'_> {
    fn run(&self, args: &[i32]) -> Result<i32, Fault> {
        let mut registers = [None; SLOTS];
        let r = registers.get_mut(..self.slots).ok_or(Fault::Operand)?;
        let mut pc = 0usize;
        for _ in 0..FUEL {
            let word = *self.code.get(pc).ok_or(Fault::NoReturn)? as usize;
            pc += 1;
            // iABC and iABx use a shared opcode and destination. A high
            // bit in an RK operand addresses the constant table.
            let op = word & 63;
            let a = (word >> 6) & 255;
            let b = word >> 23;
            let c = (word >> 14) & 511;
            let bx = word >> 14;
            let reg = |i: usize| r.get(i).copied().flatten().ok_or(Fault::Operand);
            let constant = |i: usize| self.constants.get(i).copied().ok_or(Fault::Operand);
            let rk = |i: usize| if i < 256 { reg(i) } else { constant(i - 256) };

            let value = match op {
                0 => reg(b)?,       // MOVE
                1 => constant(bx)?, // LOADK
                12 => rk(b)?.checked_add(rk(c)?).ok_or(Fault::Overflow)?,
                13 => rk(b)?.checked_sub(rk(c)?).ok_or(Fault::Overflow)?,
                14 => rk(b)?.checked_mul(rk(c)?).ok_or(Fault::Overflow)?,
                22 if a == 0 => {
                    // JMP is relative to the following instruction.
                    pc = pc
                        .checked_add_signed(bx as isize - 131071)
                        .ok_or(Fault::Operand)?;
                    continue;
                }
                23..=25 if a <= 1 => {
                    let (left, right) = (rk(b)?, rk(c)?);
                    let condition = match op {
                        23 => left == right,
                        24 => left < right,
                        _ => left <= right,
                    };
                    if condition != (a != 0) {
                        pc += 1;
                    }
                    continue;
                }
                30 if b == 2 => return reg(a), // One return value
                37 if b > 0 => {
                    // VARARG with a fixed result count. No nil or open lists.
                    let dest = r.get_mut(a..a + b - 1).ok_or(Fault::Operand)?;
                    if args.len() < dest.len() {
                        return Err(Fault::Operand);
                    }
                    for (slot, arg) in dest.iter_mut().zip(args) {
                        *slot = Some(*arg);
                    }
                    continue;
                }
                _ => return Err(Fault::Unsupported),
            };
            *r.get_mut(a).ok_or(Fault::Operand)? = Some(value);
        }
        Err(Fault::Budget)
    }
}

const CHAPTER: Program<'static> = include!("../../runtime/chapter.rs");

/// Return the same signed result as chapter.lua. A failed program hides
/// the label, leaving page navigation and the book percentage available.
pub(super) fn chapter(page: usize, next: usize, total: usize) -> i32 {
    let Ok(total) = i32::try_from(total) else {
        return -1;
    };
    let Ok(page) = i32::try_from(page) else {
        return -1;
    };
    let Ok(next) = i32::try_from(next) else {
        return -1;
    };
    CHAPTER.run(&[page, next, total]).unwrap_or(-1)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn declared_boundaries() {
        assert_eq!(chapter(0, 2, 8), -1);
        assert_eq!(chapter(9, 0, 8), -1);
        assert_eq!(chapter(8, 0, 8), -2);
        assert_eq!(chapter(2, 3, 8), 0);
        assert_eq!(chapter(2, 4, 8), 1);
        assert_eq!(chapter(2, 8, 8), 5);
        assert_eq!(chapter(2, 9, 8), 6);
        assert_eq!(chapter(2, 0, 8), 6);
        assert_eq!(chapter(2, 1, 8), 6);
        assert_eq!(chapter(1, 0, usize::MAX), -1);
    }

    #[test]
    fn bad_programs_stop_locally() {
        let run = |code: &[u32]| {
            Program {
                slots: 1,
                constants: &[],
                code,
            }
            .run(&[])
        };
        assert_eq!(run(&[63]), Err(Fault::Unsupported));
        assert_eq!(run(&[1]), Err(Fault::Operand)); // LOADK missing constant
        assert_eq!(run(&[0]), Err(Fault::Operand)); // MOVE uninitialised
        assert_eq!(run(&[22]), Err(Fault::Operand)); // JMP before start
        assert_eq!(run(&[22 | (131070 << 14)]), Err(Fault::Budget)); // JMP to itself
        assert_eq!(run(&[]), Err(Fault::NoReturn));
        assert_eq!(CHAPTER.run(&[4, 5]), Err(Fault::Operand));
        assert_eq!(
            Program {
                slots: 17,
                ..CHAPTER
            }
            .run(&[]),
            Err(Fault::Operand)
        );
    }

    #[test]
    fn another_chunk_and_checked_arithmetic() {
        // VARARG R0,2 / ADD R0,R0,R1 / MUL R0,R0,K0 / RETURN R0
        let double_sum = Program {
            slots: 2,
            constants: &[2],
            code: &[37 | 3 << 23, 12 | 1 << 14, 14 | 256 << 14, 30 | 2 << 23],
        };
        assert_eq!(double_sum.run(&[11, 12]), Ok(46));
        assert_eq!(double_sum.run(&[1, i32::MAX]), Err(Fault::Overflow));
        assert_eq!(double_sum.run(&[0, i32::MAX]), Err(Fault::Overflow));
    }
}
