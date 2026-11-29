//! The CPython extension module `rla._core`: Python arguments → the `rla`
//! module's entries → `str`, `bytes`, `int` or `None`; a Zig error →
//! `ValueError("Code: message")`, the text `rla._ref` raises.
//! Cites: `python/rla/_ref.py` (the contract); SpiceRack `src/host/pyext.zig`
//! (the approach: the limited C API declared by hand, no @cImport, one
//! `_core.abi3.so` for CPython 3.10 and later).
//!
//! Every call runs in its own arena, freed before it returns. The registry
//! table is the one module-level state: Python's import makes the module a
//! process-wide singleton, so the table is too. Calls hold the GIL.
//!
//! Contents: nothing `pub`; `export fn PyInit__core`, which CPython calls on import.

const std = @import("std");
const rla = @import("rla");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
const Diag = rla.request.Diag;

const PyObject = opaque {};

const PyMethodDef = extern struct {
    name: ?[*:0]const u8,
    meth: ?*const fn (?*PyObject, ?*PyObject) callconv(.c) ?*PyObject,
    flags: c_int,
    doc: ?[*:0]const u8,
};

const PyModuleDef = extern struct {
    // PyModuleDef_Base
    ob_refcnt: isize = 1,
    ob_type: ?*anyopaque = null,
    m_init: ?*anyopaque = null,
    m_index: isize = 0,
    m_copy: ?*anyopaque = null,
    // PyModuleDef
    m_name: [*:0]const u8,
    m_doc: ?[*:0]const u8,
    m_size: isize = -1,
    m_methods: [*]PyMethodDef,
    m_slots: ?*anyopaque = null,
    m_traverse: ?*anyopaque = null,
    m_clear: ?*anyopaque = null,
    m_free: ?*anyopaque = null,
};

extern fn PyModule_Create2(def: *PyModuleDef, api_version: c_int) ?*PyObject;
extern fn PyTuple_Size(t: *PyObject) isize;
extern fn PyTuple_GetItem(t: *PyObject, i: isize) ?*PyObject;
extern fn PyUnicode_AsUTF8AndSize(o: *PyObject, size: *isize) ?[*]const u8;
extern fn PyUnicode_FromStringAndSize(s: [*]const u8, n: isize) ?*PyObject;
extern fn PyBytes_FromStringAndSize(s: [*]const u8, n: isize) ?*PyObject;
extern fn PyBytes_AsStringAndSize(o: *PyObject, s: *?[*]u8, n: *isize) c_int;
extern fn PyLong_FromLongLong(v: c_longlong) ?*PyObject;
extern fn PyLong_AsLongLongAndOverflow(o: *PyObject, overflow: *c_int) c_longlong;
extern fn PyObject_Str(o: *PyObject) ?*PyObject;
extern fn Py_DecRef(o: ?*PyObject) void;
extern fn Py_BuildValue(format: [*:0]const u8, ...) ?*PyObject;
extern fn PyErr_Occurred() ?*PyObject;
extern fn PyErr_SetString(ty: *PyObject, msg: [*:0]const u8) void;
extern fn PyErr_NoMemory() ?*PyObject;
extern var PyExc_ValueError: *PyObject;
extern var PyExc_TypeError: *PyObject;

const METH_VARARGS = 1;

/// `Raised`: a Python exception is set. `OutOfMemory`: none is yet.
const Fail = error{ Raised, OutOfMemory };

/// An entry: arguments in, a new reference out.
const Body = fn (Allocator, *PyObject, *Diag) anyerror!*PyObject;

/// Every registry this process opened, by handle (`registry_new`).
var table: rla.registry.Table = .{};

var methods = [_]PyMethodDef{
    method("registry_new", pyRegistryNew, "registry_new() -> int"),
    method("registry_free", pyRegistryFree, "registry_free(h) -> None"),
    method("register", pyRegister, "register(h, json) -> None"),
    method("resolve", pyResolve, "resolve(h, json) -> JSON {impl, version}"),
    method("solve", pySolve, "solve(json) -> JSON {status, values, core, free, chosen}"),
    method("flatten", pyFlatten, "flatten(json) -> JSON {shapes}"),
    method("gds", pyGds, "gds(json) -> GDSII bytes"),
    method("gds_read", pyGdsRead, "gds_read(bytes, json) -> JSON {lib, units, structures}"),
    method("region", pyRegion, "region(json) -> JSON {polygons, area, rects?}"),
    method("connect", pyConnect, "connect(json) -> JSON {components, nets, shorts, opens, ...}"),
    method("check", pyCheck, "check(json) -> JSON {results}"),
    .{ .name = null, .meth = null, .flags = 0, .doc = null },
};

var module: PyModuleDef = .{
    .m_name = "_core",
    .m_doc = "rla native core: registry, exact solver, flattening, GDSII. Contract: rla._ref.",
    .m_methods = &methods,
};

// ---- private ----

fn method(
    comptime name: [*:0]const u8,
    comptime f: fn (?*PyObject, ?*PyObject) callconv(.c) ?*PyObject,
    comptime doc: [*:0]const u8,
) PyMethodDef {
    return .{ .name = name, .meth = f, .flags = METH_VARARGS, .doc = doc };
}

/// The registries outlive every call: they take memory from libc's heap.
fn gpa() Allocator {
    // tidy: allow(global-allocator-in-library) the host owns the process-wide registry table;
    // nothing above it can hand an allocator in.
    return std.heap.c_allocator;
}

/// Run one entry with its own arena; turn a Zig error into a Python one.
fn call(comptime body: Body, args: ?*PyObject) ?*PyObject {
    // tidy: allow(global-allocator-in-library) Python calls in here: there is no caller to take
    // an allocator from, and the arena is freed before the call returns.
    var arena_state: std.heap.ArenaAllocator = .init(std.heap.page_allocator);
    defer arena_state.deinit();
    const arena = arena_state.allocator();
    var diag: Diag = .{};
    const t = args orelse return typeError("arguments missing");
    return body(arena, t, &diag) catch |err| switch (err) {
        error.Raised => null,
        error.OutOfMemory => PyErr_NoMemory(),
        else => raise(arena, err, diag.msg),
    };
}

/// `ValueError(msg)`; a message the entry did not set names the error.
fn raise(arena: Allocator, err: anyerror, msg: []const u8) ?*PyObject {
    const owned = if (msg.len > 0)
        arena.dupeSentinel(u8, msg, 0)
    else
        arena.printSentinel("{t}: (no message)", .{err}, 0);
    const z = owned catch return PyErr_NoMemory();
    PyErr_SetString(PyExc_ValueError, z.ptr);
    return null;
}

fn typeError(msg: [*:0]const u8) ?*PyObject {
    PyErr_SetString(PyExc_TypeError, msg);
    return null;
}

fn arity(t: *PyObject, n: isize) Fail!void {
    if (PyTuple_Size(t) == n) return;
    _ = typeError("wrong number of arguments");
    return error.Raised;
}

fn text(t: *PyObject, i: isize) Fail![]const u8 {
    const o = PyTuple_GetItem(t, i) orelse return error.Raised;
    var n: isize = 0;
    const p = PyUnicode_AsUTF8AndSize(o, &n) orelse return error.Raised;
    assert(n >= 0);
    return p[0..@intCast(n)];
}

/// Argument `i` as a registry handle. One outside i64 is stale; its
/// message shows it as Python's `str()` does, as `_ref` would.
fn handle(arena: Allocator, t: *PyObject, i: isize, diag: *Diag) anyerror!i64 {
    const o = PyTuple_GetItem(t, i) orelse return error.Raised;
    var overflow: c_int = 0;
    const h = PyLong_AsLongLongAndOverflow(o, &overflow);
    if (overflow == 0) {
        if (h == -1 and PyErr_Occurred() != null) return error.Raised;
        return h;
    }
    const s = PyObject_Str(o) orelse return error.Raised;
    defer Py_DecRef(s);
    var n: isize = 0;
    const p = PyUnicode_AsUTF8AndSize(s, &n) orelse return error.Raised;
    try rla.request.note(arena, diag, "StaleHandle: registry {s}", .{p[0..@intCast(n)]});
    return error.StaleHandle;
}

fn str(s: []const u8) Fail!*PyObject {
    return PyUnicode_FromStringAndSize(s.ptr, @intCast(s.len)) orelse error.Raised;
}

fn none() Fail!*PyObject {
    return Py_BuildValue("") orelse error.Raised;
}

fn registryNewBody(_: Allocator, t: *PyObject, _: *Diag) anyerror!*PyObject {
    try arity(t, 0);
    const h = try table.new(gpa());
    return PyLong_FromLongLong(h) orelse error.Raised;
}

fn registryFreeBody(arena: Allocator, t: *PyObject, diag: *Diag) anyerror!*PyObject {
    try arity(t, 1);
    try table.free(arena, try handle(arena, t, 0, diag), diag);
    return none();
}

fn registerBody(arena: Allocator, t: *PyObject, diag: *Diag) anyerror!*PyObject {
    try arity(t, 2);
    const h = try handle(arena, t, 0, diag);
    try rla.registry.register(arena, &table, h, try text(t, 1), diag);
    return none();
}

fn resolveBody(arena: Allocator, t: *PyObject, diag: *Diag) anyerror!*PyObject {
    try arity(t, 2);
    const h = try handle(arena, t, 0, diag);
    return str(try rla.registry.resolve(arena, &table, h, try text(t, 1), diag));
}

fn solveBody(arena: Allocator, t: *PyObject, diag: *Diag) anyerror!*PyObject {
    try arity(t, 1);
    return str(try rla.solve.solve(arena, try text(t, 0), diag));
}

fn flattenBody(arena: Allocator, t: *PyObject, diag: *Diag) anyerror!*PyObject {
    try arity(t, 1);
    return str(try rla.flatten.flatten(arena, try text(t, 0), diag));
}

fn gdsBody(arena: Allocator, t: *PyObject, diag: *Diag) anyerror!*PyObject {
    try arity(t, 1);
    const bytes = try rla.gds.gds(arena, try text(t, 0), diag);
    return PyBytes_FromStringAndSize(bytes.ptr, @intCast(bytes.len)) orelse error.Raised;
}

/// Argument `i` as `bytes`; borrowed from the object, valid for the call.
fn bytesArg(t: *PyObject, i: isize) Fail![]const u8 {
    const o = PyTuple_GetItem(t, i) orelse return error.Raised;
    var p: ?[*]u8 = null;
    var n: isize = 0;
    if (PyBytes_AsStringAndSize(o, &p, &n) != 0) return error.Raised;
    assert(n >= 0);
    return p.?[0..@intCast(n)];
}

fn gdsReadBody(arena: Allocator, t: *PyObject, diag: *Diag) anyerror!*PyObject {
    try arity(t, 2);
    return str(try rla.gds_read.read(arena, try bytesArg(t, 0), try text(t, 1), diag));
}

fn pyGdsRead(_: ?*PyObject, a: ?*PyObject) callconv(.c) ?*PyObject {
    return call(gdsReadBody, a);
}

fn pyRegistryNew(_: ?*PyObject, a: ?*PyObject) callconv(.c) ?*PyObject {
    return call(registryNewBody, a);
}
fn pyRegistryFree(_: ?*PyObject, a: ?*PyObject) callconv(.c) ?*PyObject {
    return call(registryFreeBody, a);
}
fn pyRegister(_: ?*PyObject, a: ?*PyObject) callconv(.c) ?*PyObject {
    return call(registerBody, a);
}
fn pyResolve(_: ?*PyObject, a: ?*PyObject) callconv(.c) ?*PyObject {
    return call(resolveBody, a);
}
fn pySolve(_: ?*PyObject, a: ?*PyObject) callconv(.c) ?*PyObject {
    return call(solveBody, a);
}
fn pyFlatten(_: ?*PyObject, a: ?*PyObject) callconv(.c) ?*PyObject {
    return call(flattenBody, a);
}
fn pyGds(_: ?*PyObject, a: ?*PyObject) callconv(.c) ?*PyObject {
    return call(gdsBody, a);
}

fn regionBody(arena: Allocator, t: *PyObject, diag: *Diag) anyerror!*PyObject {
    try arity(t, 1);
    return str(try rla.region.region(arena, try text(t, 0), diag));
}
fn connectBody(arena: Allocator, t: *PyObject, diag: *Diag) anyerror!*PyObject {
    try arity(t, 1);
    return str(try rla.connect.connect(arena, try text(t, 0), diag));
}
fn checkBody(arena: Allocator, t: *PyObject, diag: *Diag) anyerror!*PyObject {
    try arity(t, 1);
    return str(try rla.check.check(arena, try text(t, 0), diag));
}
fn pyRegion(_: ?*PyObject, a: ?*PyObject) callconv(.c) ?*PyObject {
    return call(regionBody, a);
}
fn pyConnect(_: ?*PyObject, a: ?*PyObject) callconv(.c) ?*PyObject {
    return call(connectBody, a);
}
fn pyCheck(_: ?*PyObject, a: ?*PyObject) callconv(.c) ?*PyObject {
    return call(checkBody, a);
}

export fn PyInit__core() ?*PyObject {
    return PyModule_Create2(&module, 3);
}
