//! Exact constraint solve: rows `sum(coef * var) + const (== | >=) 0` in
//! integer DBU → JSON `{status, values, core, free, chosen}`.
//! Cites: `python/rla/_ref.py` `solve`, whose output this matches exactly;
//! relative-layout-atlas/docs/plan/04-relative-layout.md (difference
//! constraints, half-DBU off-grid).
//!
//! Equalities are eliminated exactly over rationals (`rational.zig`: an
//! overflow is `error.Overflow`, never a wrap), pivoting on the
//! lowest-index variable. The inequalities left over free variables must
//! be single-variable bounds or differences; they become longest-path
//! edges solved by Bellman-Ford with `_ref`'s edge order and pass count,
//! so values, cores and free lists agree.
//!
//! Optional `either` groups of alternative row lists are enumerated in
//! declaration order (mixed radix, last group fastest) for at most `tries`
//! attempts (default 256): the first satisfied attempt wins and `chosen`
//! holds the alternative index per group. All tried and none satisfied: the
//! first attempt's status with the union of every attempt's core. Attempts
//! used up with some left: `exhausted`, core = every alternative row.
//!
//! Contents:
//! - `pub const Error = error{ OutOfMemory, BadRequest, BadRow, Overflow }`
//! - `pub fn solve(arena: Allocator, text: []const u8, diag: *Diag) Error![]u8`

const std = @import("std");
const request = @import("request.zig");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
const Diag = request.Diag;
const Value = request.Value;
const Reader = request.Reader;
const Bits = std.DynamicBitSetUnmanaged;
const Q = @import("rational.zig").Q;

/// `BadRequest`: malformed request. `BadRow`: a term names a variable out of
/// range, a row's kind is neither "eq" nor "ge", an `either` group has no
/// alternatives, or `tries` is below 1. `Overflow`: a number or
/// an intermediate rational does not fit i128. An inequality left with three
/// or more free variables is not an error: it answers "unsupported" with its core.
pub const Error = error{ OutOfMemory, BadRequest, BadRow, Overflow };

const none = std.math.maxInt(u32);
/// Variables and rows are indexed by u32.
const vars_max = none - 1;
/// `tries` when the request leaves it out (`_ref`'s default).
const tries_default = 256;

const Kind = enum(u8) { eq, ge };

/// One request row. `term_*` index the accumulated, nonzero terms (first
/// occurrence order, as `_ref`'s dict); `raw_*` the terms as written.
const Row = struct {
    constant: i128,
    id: []const u8,
    term_start: u32,
    term_len: u32,
    raw_start: u32,
    raw_len: u32,
    kind: Kind,
};

/// A linear form over free variables: `sum(coefs[i] * x[vars[i]])`.
const Terms = struct {
    vars: []u32,
    coefs: []Q,
};

/// `x[var] = terms + k`, derived from the rows set in `prov`.
const Pivot = struct {
    terms: Terms,
    k: Q,
    prov: Bits,
    variable: u32,
};

/// Longest-path edge: `x[v] >= x[u] + w`, made from row `row`.
const Edge = struct {
    w: i128,
    u: u32,
    v: u32,
    row: u32,
};

/// A run of consecutive rows: one alternative of an `either` group.
const Alt = struct {
    start: u32,
    len: u32,
};

/// The alternatives `alts[first..][0..count]` of one `either` group.
const Group = struct {
    first: u32,
    count: u32,
};

const System = struct {
    rows: std.MultiArrayList(Row) = .empty,
    /// Rows `0..base` are always active; the rest belong to `alts`.
    base: u32 = 0,
    alts: std.ArrayList(Alt) = .empty,
    groups: std.ArrayList(Group) = .empty,
    /// The rows of the current attempt: base plus one alternative per group.
    active: Bits = .{},
    term_var: std.ArrayList(u32) = .empty,
    term_coef: std.ArrayList(i128) = .empty,
    raw_var: std.ArrayList(u32) = .empty,
    raw_coef: std.ArrayList(i128) = .empty,
    pivots: std.ArrayList(Pivot) = .empty,
    /// Variable → index into `pivots`, or `none` for a free variable.
    pivot_of: []u32,
    scratch: Scratch,
    n: u32,
};

/// Dense accumulator over the variables; `touched` keeps first-add order.
const Scratch = struct {
    coef: []Q,
    seen: []bool,
    touched: std.ArrayList(u32),

    fn init(arena: Allocator, n: u32) error{OutOfMemory}!Scratch {
        const s: Scratch = .{
            .coef = try arena.alloc(Q, n),
            .seen = try arena.alloc(bool, n),
            .touched = try .initCapacity(arena, n),
        };
        @memset(s.coef, Q.zero);
        @memset(s.seen, false);
        return s;
    }

    fn add(s: *Scratch, v: u32, q: Q) error{Overflow}!void {
        assert(v < s.coef.len);
        if (!s.seen[v]) {
            s.seen[v] = true;
            s.touched.appendAssumeCapacity(v);
        }
        s.coef[v] = try s.coef[v].add(q);
    }

    /// Returns the nonzero entries and clears the accumulator.
    fn collect(s: *Scratch, arena: Allocator) error{OutOfMemory}!Terms {
        var kept: u32 = 0;
        for (s.touched.items) |v| kept += @intFromBool(s.coef[v].num != 0);
        const out: Terms = .{
            .vars = try arena.alloc(u32, kept),
            .coefs = try arena.alloc(Q, kept),
        };
        var i: u32 = 0;
        for (s.touched.items) |v| {
            if (s.coef[v].num != 0) {
                out.vars[i] = v;
                out.coefs[i] = s.coef[v];
                i += 1;
            }
            s.coef[v] = Q.zero;
            s.seen[v] = false;
        }
        assert(i == kept);
        s.touched.clearRetainingCapacity();
        return out;
    }
};

const Sub = struct {
    terms: Terms,
    k: Q,
    prov: Bits,
};

/// One arena and diagnostic per test.
const Fixture = struct {
    arena: std.heap.ArenaAllocator,
    diag: Diag = .{},

    fn run(f: *Fixture, text: []const u8) Error![]u8 {
        return solve(f.arena.allocator(), text, &f.diag);
    }
};

/// The result `_out` writes. `values` null means n zeros.
const Answer = struct {
    status: []const u8,
    values: ?[]const i128 = null,
    core: ?Bits = null,
    free: []const u32 = &.{},
    chosen: []const u32 = &.{},
};

/// Solves the request `{vars, rows}`; returns the JSON answer in `arena`.
/// On error, `diag.msg` holds `_ref`'s `ValueError` text.
pub fn solve(arena: Allocator, text: []const u8, diag: *Diag) Error![]u8 {
    return run(arena, text, diag) catch |e| {
        if (e == error.Overflow and diag.msg.len == 0)
            try request.note(arena, diag, "Overflow: exact arithmetic exceeds 128 bits", .{});
        return e;
    };
}

// ---- private ----

fn run(arena: Allocator, text: []const u8, diag: *Diag) Error![]u8 {
    const rd: Reader = .{ .arena = arena, .diag = diag };
    const root = try rd.parse(text);
    const vars = try rd.arrayAt(root, "vars");
    const rows = try rd.arrayAt(root, "rows");
    if (vars.len > vars_max or rows.len > vars_max)
        return rd.fail("more than {d} vars or rows", .{vars_max});
    const n: u32 = @intCast(vars.len);
    var sys: System = .{
        .pivot_of = try arena.alloc(u32, n),
        .scratch = try .init(arena, n),
        .n = n,
    };
    @memset(sys.pivot_of, none);
    for (rows) |row| try parseRow(rd, &sys, row);
    assert(sys.rows.len == rows.len);
    sys.base = @intCast(rows.len);
    try parseEither(rd, &sys, root);
    const tries = if (Reader.fieldOr(root, "tries")) |t| try rd.int(t, "tries") else tries_default;
    if (tries < 1) {
        try note(rd, "BadRow: tries {d} < 1", .{tries});
        return error.BadRow;
    }
    sys.active = try Bits.initEmpty(arena, sys.rows.len);
    return writeAnswer(arena, &sys, try enumerate(arena, &sys, tries));
}

/// Reads the optional `either` groups; their rows follow the base rows.
fn parseEither(rd: Reader, sys: *System, root: Value) Error!void {
    const groups = if (Reader.fieldOr(root, "either")) |e| try rd.array(e, "either") else &.{};
    for (groups) |group| {
        const alts = try rd.arrayAt(group, "alts");
        if (alts.len == 0) {
            const id = try rd.stringAt(group, "id");
            try note(rd, "BadRow: either {s} has no alternatives", .{id});
            return error.BadRow;
        }
        if (alts.len > vars_max) return rd.fail("more than {d} alternatives", .{vars_max});
        try sys.groups.append(rd.arena, .{
            .first = @intCast(sys.alts.items.len),
            .count = @intCast(alts.len),
        });
        for (alts) |alt| {
            const start: u32 = @intCast(sys.rows.len);
            for (try rd.array(alt, "alternative")) |row| try parseRow(rd, sys, row);
            if (sys.rows.len > vars_max) return rd.fail("more than {d} rows", .{vars_max});
            const len: u32 = @intCast(sys.rows.len - start);
            try sys.alts.append(rd.arena, .{ .start = start, .len = len });
        }
    }
    assert(sys.groups.items.len == groups.len);
    assert(sys.alts.items.len >= groups.len);
}

/// Tries the alternative combinations in declaration order, at most `tries`.
fn enumerate(arena: Allocator, sys: *System, tries: i128) Error!Answer {
    assert(tries >= 1);
    const choice = try arena.alloc(u32, sys.groups.items.len);
    @memset(choice, 0);
    var first: ?Answer = null;
    var core = try Bits.initEmpty(arena, sys.rows.len);
    var attempt: i128 = 0;
    while (attempt < tries) : (attempt += 1) {
        activate(sys, choice);
        var answer = try eliminate(arena, sys) orelse try bound(arena, sys);
        if (std.mem.eql(u8, answer.status, "satisfied")) {
            assert(answer.core == null);
            answer.chosen = choice;
            return answer;
        }
        if (first == null) first = answer;
        if (answer.core) |c| core.setUnion(c);
        if (!advance(sys, choice)) return .{ .status = first.?.status, .core = core };
    }
    assert(attempt == tries);
    var alternatives = try Bits.initEmpty(arena, sys.rows.len);
    alternatives.setRangeValue(.{ .start = sys.base, .end = sys.rows.len }, true);
    return .{ .status = "exhausted", .core = alternatives };
}

/// Resets the pivots and activates the base rows plus the chosen alternatives.
fn activate(sys: *System, choice: []const u32) void {
    assert(choice.len == sys.groups.items.len);
    sys.pivots.clearRetainingCapacity();
    @memset(sys.pivot_of, none);
    sys.active.unsetAll();
    sys.active.setRangeValue(.{ .start = 0, .end = sys.base }, true);
    for (sys.groups.items, choice) |g, c| {
        assert(c < g.count);
        const alt = sys.alts.items[g.first + c];
        sys.active.setRangeValue(.{ .start = alt.start, .end = alt.start + alt.len }, true);
    }
    assert(sys.active.count() >= sys.base);
}

/// The next combination, last group fastest; false after the last one.
fn advance(sys: *System, choice: []u32) bool {
    assert(choice.len == sys.groups.items.len);
    var i = choice.len;
    while (i > 0) {
        i -= 1;
        choice[i] += 1;
        if (choice[i] < sys.groups.items[i].count) return true;
        choice[i] = 0;
    }
    for (choice) |c| assert(c == 0);
    return false;
}

/// Reads one row: its terms (range-checked first, as `_ref`), then kind,
/// const and id.
fn parseRow(rd: Reader, sys: *System, row: Value) Error!void {
    const terms = try rd.arrayAt(row, "terms");
    const raw_start: u32 = @intCast(sys.raw_var.items.len);
    const term_start: u32 = @intCast(sys.term_var.items.len);
    const acc = &sys.scratch;
    for (terms) |term| {
        const vc = try rd.pair(term, "term");
        if (vc[0] < 0 or vc[0] >= sys.n) {
            const id = try rd.stringAt(row, "id");
            try note(rd, "BadRow: {s} names variable {d} of {d}", .{ id, vc[0], sys.n });
            return error.BadRow;
        }
        const v: u32 = @intCast(vc[0]);
        try sys.raw_var.append(rd.arena, v);
        try sys.raw_coef.append(rd.arena, vc[1]);
        try acc.add(v, Q.int(vc[1]));
    }
    const accumulated = try acc.collect(rd.arena);
    for (accumulated.vars, accumulated.coefs) |v, c| {
        assert(c.den == 1);
        try sys.term_var.append(rd.arena, v);
        try sys.term_coef.append(rd.arena, c.num);
    }
    const kind_value = try rd.field(row, "kind");
    const constant = try rd.intAt(row, "const");
    const id = try rd.stringAt(row, "id");
    const kind = parseKind(kind_value) orelse {
        const shown = if (kind_value == .string)
            kind_value.string
        else
            try std.json.Stringify.valueAlloc(rd.arena, kind_value, .{});
        try note(rd, "BadRow: {s} kind {s}", .{ id, shown });
        return error.BadRow;
    };
    try sys.rows.append(rd.arena, .{
        .constant = constant,
        .id = id,
        .term_start = term_start,
        .term_len = @intCast(accumulated.vars.len),
        .raw_start = raw_start,
        .raw_len = @intCast(terms.len),
        .kind = kind,
    });
}

fn parseKind(v: Value) ?Kind {
    if (v != .string) return null;
    return std.meta.stringToEnum(Kind, v.string);
}

fn note(rd: Reader, comptime fmt: []const u8, args: anytype) error{OutOfMemory}!void {
    try request.note(rd.arena, rd.diag, fmt, args);
}

/// Eliminates the equalities in row order. Returns an `infeasible` answer
/// for a contradictory one, null when all are consistent.
fn eliminate(arena: Allocator, sys: *System) Error!?Answer {
    const rows = sys.rows.slice();
    for (rows.items(.kind), 0..) |kind, r| {
        if (kind != .eq or !sys.active.isSet(r)) continue;
        const sub = try substitute(arena, sys, @intCast(r));
        if (sub.terms.vars.len == 0) {
            if (sub.k.num != 0) return .{ .status = "infeasible", .core = sub.prov };
            continue;
        }
        // Pivot: the lowest-index variable left.
        var at: u32 = 0;
        for (sub.terms.vars, 0..) |v, i| {
            if (v < sub.terms.vars[at]) at = @intCast(i);
        }
        const p = sub.terms.vars[at];
        const cp = sub.terms.coefs[at];
        const expr: Terms = .{
            .vars = try arena.alloc(u32, sub.terms.vars.len - 1),
            .coefs = try arena.alloc(Q, sub.terms.vars.len - 1),
        };
        var j: u32 = 0;
        for (sub.terms.vars, sub.terms.coefs) |v, c| {
            if (v == p) continue;
            expr.vars[j] = v;
            expr.coefs[j] = try (try c.neg()).div(cp);
            j += 1;
        }
        assert(j == expr.vars.len);
        const k = try (try sub.k.neg()).div(cp);
        const new: Pivot = .{ .terms = expr, .k = k, .prov = sub.prov, .variable = p };
        for (sys.pivots.items) |*q| try replace(arena, sys, q, new);
        assert(sys.pivot_of[p] == none);
        sys.pivot_of[p] = @intCast(sys.pivots.items.len);
        try sys.pivots.append(arena, new);
    }
    return null;
}

/// Replaces `new.variable` in pivot `q` by `new`'s expression, as `_ref`'s
/// back-elimination.
fn replace(arena: Allocator, sys: *System, q: *Pivot, new: Pivot) Error!void {
    assert(q.variable != new.variable);
    const p = new.variable;
    const expr = new.terms;
    const at = std.mem.indexOfScalar(u32, q.terms.vars, p) orelse return;
    const a = q.terms.coefs[at];
    for (q.terms.vars, q.terms.coefs) |v, c| {
        if (v != p) try sys.scratch.add(v, c);
    }
    for (expr.vars, expr.coefs) |v, c| try sys.scratch.add(v, try a.mul(c));
    q.terms = try sys.scratch.collect(arena);
    q.k = try q.k.add(try a.mul(new.k));
    q.prov.setUnion(new.prov);
    assert(std.mem.indexOfScalar(u32, q.terms.vars, p) == null);
}

/// Row `r` with every pivot variable replaced by its expression.
fn substitute(arena: Allocator, sys: *System, r: u32) Error!Sub {
    const row = sys.rows.get(r);
    var k = Q.int(row.constant);
    const end = row.term_start + row.term_len;
    for (sys.term_var.items[row.term_start..end], sys.term_coef.items[row.term_start..end]) |v, c| {
        const at = sys.pivot_of[v];
        if (at == none) {
            try sys.scratch.add(v, Q.int(c));
            continue;
        }
        const piv = sys.pivots.items[at];
        const a = Q.int(c);
        for (piv.terms.vars, piv.terms.coefs) |pv, pc| try sys.scratch.add(pv, try a.mul(pc));
        k = try k.add(try a.mul(piv.k));
    }
    const terms = try sys.scratch.collect(arena);
    for (terms.vars) |v| assert(sys.pivot_of[v] == none);
    return .{ .terms = terms, .k = k, .prov = try rowProv(arena, sys, r) };
}

/// The rows behind row `r` after substitution: `r` and every pivot it names.
fn rowProv(arena: Allocator, sys: *System, r: u32) Error!Bits {
    const row = sys.rows.get(r);
    var prov = try Bits.initEmpty(arena, sys.rows.len);
    prov.set(r);
    for (sys.term_var.items[row.term_start..][0..row.term_len]) |v| {
        if (sys.pivot_of[v] != none) prov.setUnion(sys.pivots.items[sys.pivot_of[v]].prov);
    }
    assert(prov.isSet(r));
    return prov;
}

/// Turns the inequalities into edges, runs Bellman-Ford and checks the result.
fn bound(arena: Allocator, sys: *System) Error!Answer {
    const kinds = sys.rows.items(.kind);
    var edges: std.MultiArrayList(Edge) = .empty;
    // At most one edge per row.
    try edges.ensureTotalCapacity(arena, kinds.len);
    for (kinds, 0..) |kind, r| {
        if (kind != .ge or !sys.active.isSet(r)) continue;
        const row: u32 = @intCast(r);
        const sub = try substitute(arena, sys, row);
        const vars = sub.terms.vars;
        const coefs = sub.terms.coefs;
        switch (vars.len) {
            0 => if (sub.k.num < 0) return .{ .status = "infeasible", .core = sub.prov },
            1 => edges.appendAssumeCapacity(try single(sys.n, vars[0], coefs[0], sub.k, row)),
            2 => edges.appendAssumeCapacity(try difference(sub.terms, sub.k, row) orelse
                return .{ .status = "unsupported", .core = sub.prov }),
            else => return .{ .status = "unsupported", .core = sub.prov },
        }
    }
    assert(edges.len <= kinds.len);
    return longest(arena, sys, edges.slice());
}

/// `k * x[v] + c >= 0` as an edge to or from the zero node `zero`.
fn single(zero: u32, v: u32, k: Q, c: Q, row: u32) error{Overflow}!Edge {
    assert(k.num != 0);
    if (k.num > 0) {
        const lower = (try (try c.neg()).div(k)).ceil();
        return .{ .u = zero, .v = v, .w = lower, .row = row };
    }
    const upper = (try c.div(try k.neg())).floor();
    return .{ .u = v, .v = zero, .w = try std.math.sub(i128, 0, upper), .row = row };
}

/// `ki * x[i] + kj * x[j] + c >= 0` (i < j) as an edge when `ki == -kj`, else null.
fn difference(terms: Terms, c: Q, row: u32) error{Overflow}!?Edge {
    assert(terms.vars.len == 2);
    const lo: u32 = @intFromBool(terms.vars[1] < terms.vars[0]);
    const i = terms.vars[lo];
    const j = terms.vars[1 - lo];
    const ki = terms.coefs[lo];
    const kj = terms.coefs[1 - lo];
    const opposite = try ki.neg();
    if (opposite.num != kj.num or opposite.den != kj.den) return null;
    const minus_c = try c.neg();
    if (ki.num > 0) return .{ .u = j, .v = i, .w = (try minus_c.div(ki)).ceil(), .row = row };
    return .{ .u = i, .v = j, .w = (try minus_c.div(kj)).ceil(), .row = row };
}

/// Bellman-Ford for longest paths from all-zero starts, node `n` the zero.
/// `n + 2` passes; a change in the last one means a positive cycle.
fn longest(arena: Allocator, sys: *System, edges: std.MultiArrayList(Edge).Slice) Error!Answer {
    const nodes = sys.n + 1;
    for (edges.items(.u), edges.items(.v)) |u, v| {
        assert(u < nodes);
        assert(v < nodes);
    }
    const x = try arena.alloc(i128, nodes);
    const pred = try arena.alloc(u32, nodes);
    const pred_row = try arena.alloc(u32, nodes);
    @memset(x, 0);
    @memset(pred, none);
    @memset(pred_row, none);
    const us = edges.items(.u);
    const vs = edges.items(.v);
    const ws = edges.items(.w);
    const rs = edges.items(.row);
    var pass: u32 = 0;
    while (pass < nodes + 1) : (pass += 1) {
        var changed: u32 = none;
        for (us, vs, ws, rs) |u, v, w, r| {
            const cand = try std.math.add(i128, x[u], w);
            if (cand > x[v]) {
                x[v] = cand;
                pred[v] = u;
                pred_row[v] = r;
                changed = v;
            }
        }
        if (changed == none) break;
        if (pass == nodes) return .{
            .status = "infeasible",
            .core = try cycle(arena, sys, pred, pred_row, changed),
        };
    }
    return values(arena, sys, x);
}

/// The rows on the positive cycle reached by walking `nodes` steps back from `start`.
fn cycle(
    arena: Allocator,
    sys: *System,
    pred: []const u32,
    pred_row: []const u32,
    start: u32,
) Error!Bits {
    assert(pred.len == pred_row.len);
    var v = start;
    for (0..pred.len) |_| {
        // A node changed in the last pass has a predecessor chain into a cycle.
        assert(pred[v] != none);
        v = pred[v];
    }
    var ids = try Bits.initEmpty(arena, sys.rows.len);
    var u = v;
    var steps: u32 = 0;
    // Bound: a cycle has at most `pred.len` nodes; ends back at `v`.
    while (true) : (steps += 1) {
        assert(steps < pred.len);
        ids.setUnion(try rowProv(arena, sys, pred_row[u]));
        u = pred[u];
        if (u == v) return ids;
    }
}

/// Values from the longest paths, pivots back-substituted, then the
/// off-grid and violated checks.
fn values(arena: Allocator, sys: *System, x: []const i128) Error!Answer {
    assert(x.len == sys.n + 1);
    const shift = x[sys.n];
    const vals = try arena.alloc(Q, sys.n);
    for (vals, x[0..sys.n]) |*val, xv| val.* = Q.int(try std.math.sub(i128, xv, shift));
    for (sys.pivots.items) |piv| {
        var val = piv.k;
        for (piv.terms.vars, piv.terms.coefs) |v, c| {
            assert(sys.pivot_of[v] == none);
            val = try val.add(try c.mul(vals[v]));
        }
        vals[piv.variable] = val;
    }
    var off = try Bits.initEmpty(arena, sys.rows.len);
    var any_off = false;
    for (sys.pivots.items) |piv| {
        if (vals[piv.variable].den == 1) continue;
        off.setUnion(piv.prov);
        any_off = true;
    }
    if (any_off) return .{ .status = "off_grid", .core = off };
    const ints = try arena.alloc(i128, sys.n);
    for (ints, vals) |*i, val| {
        assert(val.den == 1);
        i.* = val.num;
    }
    return check(arena, sys, ints);
}

/// `_ref`'s final pass over the active rows as written: the first violated
/// row, else `satisfied` with the variables no nonzero coefficient names.
fn check(arena: Allocator, sys: *System, ints: []const i128) Error!Answer {
    const rows = sys.rows.slice();
    const used = try arena.alloc(bool, sys.n);
    @memset(used, false);
    for (0..rows.len) |r| {
        if (!sys.active.isSet(r)) continue;
        const start = rows.items(.raw_start)[r];
        const len = rows.items(.raw_len)[r];
        var s = rows.items(.constant)[r];
        for (sys.raw_var.items[start..][0..len], sys.raw_coef.items[start..][0..len]) |v, c| {
            s = try std.math.add(i128, s, try std.math.mul(i128, c, ints[v]));
            if (c != 0) used[v] = true;
        }
        const bad = switch (rows.items(.kind)[r]) {
            .eq => s != 0,
            .ge => s < 0,
        };
        if (bad) {
            var core = try Bits.initEmpty(arena, rows.len);
            core.set(r);
            return .{ .status = "violated", .core = core };
        }
    }
    var free: std.ArrayList(u32) = try .initCapacity(arena, sys.n);
    for (used, 0..) |u, v| {
        if (!u) free.appendAssumeCapacity(@intCast(v));
    }
    assert(free.items.len <= sys.n);
    return .{ .status = "satisfied", .values = ints, .free = free.items };
}

fn writeAnswer(arena: Allocator, sys: *System, answer: Answer) Error![]u8 {
    var aw: std.Io.Writer.Allocating = .init(arena);
    const w = &aw.writer;
    writeJson(arena, w, sys, answer) catch |e| switch (e) {
        error.WriteFailed, error.OutOfMemory => return error.OutOfMemory,
    };
    assert(aw.written().len > 0);
    return aw.written();
}

fn writeJson(arena: Allocator, w: *std.Io.Writer, sys: *System, answer: Answer) !void {
    if (answer.values) |vals| assert(vals.len == sys.n);
    try w.writeAll("{\"status\": ");
    try std.json.Stringify.encodeJsonString(answer.status, .{}, w);
    try w.writeAll(", \"values\": [");
    for (0..sys.n) |v| {
        if (v > 0) try w.writeAll(", ");
        try w.print("{d}", .{if (answer.values) |vals| vals[v] else 0});
    }
    try w.writeAll("], \"core\": [");
    const ids = try coreIds(arena, sys, answer.core);
    for (ids, 0..) |id, i| {
        if (i > 0) try w.writeAll(", ");
        try std.json.Stringify.encodeJsonString(id, .{}, w);
    }
    try w.writeAll("], \"free\": [");
    for (answer.free, 0..) |v, i| {
        if (i > 0) try w.writeAll(", ");
        try w.print("{d}", .{v});
    }
    try w.writeAll("], \"chosen\": [");
    for (answer.chosen, 0..) |c, i| {
        if (i > 0) try w.writeAll(", ");
        try w.print("{d}", .{c});
    }
    try w.writeAll("]}");
}

/// The distinct ids of the rows in `core`, sorted by code point (`sorted(set)`).
fn coreIds(arena: Allocator, sys: *System, core: ?Bits) error{OutOfMemory}![]const []const u8 {
    const set = core orelse return &.{};
    const all = try arena.alloc([]const u8, set.count());
    var it = set.iterator(.{});
    var i: u32 = 0;
    while (it.next()) |r| : (i += 1) all[i] = sys.rows.items(.id)[r];
    assert(i == all.len);
    std.mem.sort([]const u8, all, {}, lessThan);
    var kept: u32 = 0;
    for (all) |id| {
        if (kept > 0 and std.mem.eql(u8, all[kept - 1], id)) continue;
        all[kept] = id;
        kept += 1;
    }
    return all[0..kept];
}

fn lessThan(_: void, a: []const u8, b: []const u8) bool {
    return std.mem.lessThan(u8, a, b);
}

test "equality chain" {
    var f: Fixture = .{ .arena = .init(std.testing.allocator) };
    defer f.arena.deinit();
    const out = try f.run(
        \\{"vars": ["a", "b", "c"], "rows": [
        \\ {"id": "r1", "kind": "eq", "terms": [[1, 1], [0, -1]], "const": -5},
        \\ {"id": "r2", "kind": "eq", "terms": [[2, 1], [1, -1]], "const": -7},
        \\ {"id": "r3", "kind": "ge", "terms": [[0, 1]], "const": -3}]}
    );
    try std.testing.expectEqualStrings(
        \\{"status": "satisfied", "values": [3, 8, 15], "core": [], "free": [], "chosen": []}
    , out);
}

test "half-DBU is off_grid" {
    var f: Fixture = .{ .arena = .init(std.testing.allocator) };
    defer f.arena.deinit();
    const out = try f.run(
        \\{"vars": ["m", "a"], "rows": [
        \\ {"id": "mid", "kind": "eq", "terms": [[0, 2], [1, -1]], "const": -1}]}
    );
    try std.testing.expectEqualStrings(
        \\{"status": "off_grid", "values": [0, 0], "core": ["mid"], "free": [], "chosen": []}
    , out);
}

test "positive cycle is infeasible with its rows as the core" {
    var f: Fixture = .{ .arena = .init(std.testing.allocator) };
    defer f.arena.deinit();
    const out = try f.run(
        \\{"vars": ["a", "b", "c"], "rows": [
        \\ {"id": "free", "kind": "ge", "terms": [[2, 1]], "const": 0},
        \\ {"id": "ab", "kind": "ge", "terms": [[1, 1], [0, -1]], "const": -1},
        \\ {"id": "ba", "kind": "ge", "terms": [[0, 1], [1, -1]], "const": -1}]}
    );
    try std.testing.expectEqualStrings("{\"status\": \"infeasible\", \"values\": [0, 0, 0], " ++
        "\"core\": [\"ab\", \"ba\"], \"free\": [], \"chosen\": []}", out);
}

test "an upper bound gives a negative value" {
    var f: Fixture = .{ .arena = .init(std.testing.allocator) };
    defer f.arena.deinit();
    const out = try f.run(
        \\{"vars": ["a", "b"], "rows": [
        \\ {"id": "ub", "kind": "ge", "terms": [[0, -1]], "const": -5}]}
    );
    try std.testing.expectEqualStrings(
        \\{"status": "satisfied", "values": [-5, -5], "core": [], "free": [1], "chosen": []}
    , out);
}

test "a non-difference inequality is unsupported" {
    var f: Fixture = .{ .arena = .init(std.testing.allocator) };
    defer f.arena.deinit();
    const out = try f.run(
        \\{"vars": ["a", "b"], "rows": [
        \\ {"id": "sum", "kind": "ge", "terms": [[0, 1], [1, 2]], "const": 0}]}
    );
    try std.testing.expectEqualStrings(
        \\{"status": "unsupported", "values": [0, 0], "core": ["sum"], "free": [], "chosen": []}
    , out);
    try std.testing.expectError(error.BadRow, f.run(
        \\{"vars": ["a"], "rows": [{"id": "x", "kind": "eq", "terms": [[3, 1]], "const": 0}]}
    ));
    try std.testing.expectEqualStrings("BadRow: x names variable 3 of 1", f.diag.msg);
    const three = try f.run(
        \\{"vars": ["a", "b", "c"], "rows": [
        \\ {"id": "t", "kind": "ge", "terms": [[0, 1], [1, 1], [2, 1]], "const": 0}]}
    );
    try std.testing.expectEqualStrings(
        \\{"status": "unsupported", "values": [0, 0, 0], "core": ["t"], "free": [], "chosen": []}
    , three);
}

test "either keeps the first feasible alternative" {
    var f: Fixture = .{ .arena = .init(std.testing.allocator) };
    defer f.arena.deinit();
    const out = try f.run(
        \\{"vars": ["a"], "rows": [{"id": "lo", "kind": "ge", "terms": [[0, 1]], "const": -5}],
        \\ "either": [{"id": "e", "alts": [
        \\  [{"id": "a1", "kind": "ge", "terms": [[0, -1]], "const": 2}],
        \\  [{"id": "a2", "kind": "eq", "terms": [[0, 1]], "const": -9}],
        \\  [{"id": "a3", "kind": "eq", "terms": [[0, 1]], "const": -7}]]}]}
    );
    try std.testing.expectEqualStrings(
        \\{"status": "satisfied", "values": [9], "core": [], "free": [], "chosen": [1]}
    , out);
    const exhausted = try f.run(
        \\{"vars": ["a"], "rows": [{"id": "lo", "kind": "ge", "terms": [[0, 1]], "const": -5}],
        \\ "tries": 1, "either": [{"id": "e", "alts": [
        \\  [{"id": "a1", "kind": "ge", "terms": [[0, -1]], "const": 2}],
        \\  [{"id": "a2", "kind": "eq", "terms": [[0, 1]], "const": -9}]]}]}
    );
    try std.testing.expectEqualStrings(
        \\{"status": "exhausted", "values": [0], "core": ["a1", "a2"], "free": [], "chosen": []}
    , exhausted);
    try std.testing.expectError(error.BadRow, f.run(
        \\{"vars": [], "rows": [], "either": [{"id": "e", "alts": []}]}
    ));
    try std.testing.expectEqualStrings("BadRow: either e has no alternatives", f.diag.msg);
}
