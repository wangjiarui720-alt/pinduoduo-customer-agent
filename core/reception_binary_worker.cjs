'use strict';
// PRIVATE JSON-lines candidate worker. stdout is an in-memory IPC channel, never a log.
// Host supplies an explicit Node executable and this absolute script path; no runtime discovery.
// Package all three sibling .cjs resources; dependencies are verified from the bytes executed.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const Module = require('node:module');

const PARSER_SHA256 = '59b0be3f5a3c4ed9403bd0fac54f4325cc63135e75fc55abc26cde8b16ab8a57';
const CANDIDATE_SHA256 = 'ce297b8b88afcd25f351810ac43f962fb4125439d74ffb34904808e00bd2741a';
const MAX_FRAME = 262144;
const MAX_BASE64 = Math.ceil(MAX_FRAME / 3) * 4;
const MAX_LINE = MAX_BASE64 + 256;
const DIAGNOSTICS = new Set(['INPUT_INVALID', 'FRAME_LIMIT', 'FRAME_TOO_SHORT', 'DECOMPRESSION_UNVERIFIED',
  'DECOMPRESSED_LIMIT', 'OPERATION_LIMIT', 'FIELD_LIMIT', 'PROTOBUF_INVALID', 'PROTOBUF_WIRE_UNVERIFIED',
  'METADATA_LIMIT', 'SCHEMA_PATH_NOT_FOUND', 'READ_FAILED']);
const PATHS = ['8/6/500/5', '6/2041/1/2'];
const PATH_LEVEL_STATUS = new Set(['NOT_ATTEMPTED', 'MATCHED', 'FIELD_NOT_FOUND', 'FIELD_WIRE_UNVERIFIED',
  'DUPLICATE_FIELD', 'PROTOBUF_INVALID', 'PROTOBUF_WIRE_UNVERIFIED', 'FIELD_LIMIT', 'OPERATION_LIMIT']);
const KEYS = ['s:client_message_id', 'sender_role', 'security_conversation_id', 'security_biz_conversation_id',
  'conversationId', 'pigeon_cid', 'talk_id', 'sender', 'receiver_id', 'security_sender_id', 'security_receiver_id', 'shop_id'];
let fatal = false;
function fail(code) {
  if (fatal) return;
  fatal = true;
  process.stdin.pause();
  process.stderr.write(code + '\n', () => process.exit(2));
}
process.on('uncaughtException', () => fail('BINARY_WORKER_FAILED'));
process.on('unhandledRejection', () => fail('BINARY_WORKER_FAILED'));
process.stdin.on('error', () => fail('BINARY_WORKER_STDIN_FAILED'));
process.stdout.on('error', () => fail('BINARY_WORKER_STDOUT_FAILED'));

let inspect, publicView;
function loadPinned(name, hash) {
  const filename = fs.realpathSync(path.join(__dirname, name));
  const source = fs.readFileSync(filename);
  if (crypto.createHash('sha256').update(source).digest('hex') !== hash) throw 0;
  const loaded = new Module(filename, module);
  loaded.filename = filename;
  loaded.paths = Module._nodeModulePaths(__dirname);
  loaded._compile(source.toString('utf8'), filename);
  loaded.loaded = true;
  require.cache[filename] = loaded;
  return loaded.exports;
}
try {
  loadPinned('reception_binary_metadata.cjs', PARSER_SHA256);
  const candidate = loadPinned('reception_binary_codec.cjs', CANDIDATE_SHA256);
  inspect = candidate.inspectBinaryCandidate;
  publicView = candidate.publicCandidateMetadata;
  if (typeof inspect !== 'function' || typeof publicView !== 'function') throw 0;
} catch (_) {
  fail('BINARY_WORKER_PARSER_UNVERIFIED');
}

const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const exact = (value, keys) => object(value) && Object.keys(value).length === keys.length && keys.every(k => Object.hasOwn(value, k));
const integer = (value, max) => Number.isSafeInteger(value) && value >= 0 && value <= max;
const sequence = value => integer(value, 2147483647) && value >= 1;
function checkedMetadata(value) {
  if (!exact(value, ['schema_version', 'source', 'readonly', 'values_redacted', 'can_schedule', 'official_id_verified', 'status', 'diagnostics', 'header', 'paths']) ||
      value.schema_version !== 1 || value.source !== 'onedesk_binary_layout_metadata' || value.readonly !== true ||
      value.values_redacted !== true || value.can_schedule !== false || value.official_id_verified !== false ||
      !['METADATA_READ', 'UNVERIFIED'].includes(value.status) || !Array.isArray(value.diagnostics) ||
      value.diagnostics.length > 1 || !value.diagnostics.every(d => DIAGNOSTICS.has(d))) throw 0;
  const h = value.header;
  if (!exact(h, ['frame_size', 'heuristic_recognized', 'payload_offset', 'payload_offset_fallback', 'compression_code', 'decompressed_size']) ||
      !integer(h.frame_size, MAX_FRAME) || typeof h.heuristic_recognized !== 'boolean' || !integer(h.payload_offset, MAX_FRAME) ||
      typeof h.payload_offset_fallback !== 'boolean' || !integer(h.decompressed_size, 1048576) ||
      !(h.compression_code === null || (Number.isInteger(h.compression_code) && h.compression_code >= -32768 && h.compression_code <= 32767))) throw 0;
  if (!Array.isArray(value.paths) || value.paths.length !== 2) throw 0;
  for (let i = 0; i < 2; i++) {
    const r = value.paths[i];
    if (!exact(r, ['path', 'components_found', 'found', 'endpoint_fields', 'content_nonempty', 'metadata_entries',
      'metadata_duplicate_keys', 'unknown_metadata_key_count', 'known_key_presence']) || r.path !== PATHS[i] ||
      !integer(r.components_found, 4) || typeof r.found !== 'boolean' || !integer(r.endpoint_fields, 4096) ||
      !(r.content_nonempty === null || typeof r.content_nonempty === 'boolean') || !integer(r.metadata_entries, 128) ||
      typeof r.metadata_duplicate_keys !== 'boolean' || !integer(r.unknown_metadata_key_count, 128) ||
      !exact(r.known_key_presence, KEYS) || !KEYS.every(k => typeof r.known_key_presence[k] === 'boolean')) throw 0;
  }
  return value;
}

const CANDIDATE_CODES = new Set(['METADATA_UNVERIFIED', 'COMPRESSION_UNVERIFIED', 'DECOMPRESSION_UNVERIFIED',
  'DECOMPRESSED_LIMIT', 'OPERATION_LIMIT', 'FIELD_LIMIT', 'PROTOBUF_INVALID', 'PROTOBUF_WIRE_UNVERIFIED',
  'DUPLICATE_PATH_FIELD', 'MULTIPLE_PATHS_UNVERIFIED', 'CONTENT_UNVERIFIED', 'DUPLICATE_CONTENT',
  'METADATA_LIMIT', 'METADATA_ENTRY_UNVERIFIED', 'DUPLICATE_METADATA_KEY', 'METADATA_VALUE_UNVERIFIED',
  'REQUIRED_METADATA_MISSING', 'IDENTITY_UNVERIFIED', 'CONVERSATION_CONFLICT', 'ROLE_UNVERIFIED',
  'TYPE_UNVERIFIED', 'READ_FAILED']);
function checkedPrivateResult(value) {
  if (!exact(value, ['schema_version', 'source', 'private_payload', 'readonly', 'text_exported', 'can_schedule',
    'official_id_verified', 'status', 'diagnostics', 'candidate', 'metadata', 'format']) || value.schema_version !== 1 ||
    value.source !== 'onedesk_binary_private_candidate' || value.private_payload !== true || value.readonly !== true ||
    value.text_exported !== true || value.can_schedule !== false || value.official_id_verified !== false ||
    !['CANDIDATE_READ', 'UNVERIFIED'].includes(value.status) || !Array.isArray(value.diagnostics) ||
    value.diagnostics.length > 1 || !value.diagnostics.every(code => CANDIDATE_CODES.has(code))) throw 0;
  checkedMetadata(value.metadata);
  const f = value.format;
  if (!exact(f, ['layer', 'available', 'root_tlv_valid', 'root_field_count', 'root_field_shapes', 'shape_truncated',
    'utf8_json', 'gzip_magic', 'zlib_magic', 'known_paths_basis', 'known_paths_status', 'known_paths', 'structural_root_field8']) || f.layer !== 'raw_frame' ||
    !['available', 'root_tlv_valid', 'shape_truncated', 'utf8_json', 'gzip_magic', 'zlib_magic'].every(k => typeof f[k] === 'boolean') ||
    !integer(f.root_field_count, 4096) || !Array.isArray(f.root_field_shapes) || f.root_field_shapes.length > 16) throw 0;
  const shapes = new Set(); let count = 0;
  for (const item of f.root_field_shapes) {
    if (!exact(item, ['field_number', 'wire_type', 'count']) || !integer(item.field_number, 536870911) || item.field_number < 1 ||
      ![0, 1, 2, 5].includes(item.wire_type) || !integer(item.count, 4096) || item.count < 1) throw 0;
    const key = item.field_number + ':' + item.wire_type;
    if (shapes.has(key)) throw 0;
    shapes.add(key); count += item.count;
  }
  if (count > f.root_field_count || (!f.root_tlv_valid && (f.root_field_count || f.root_field_shapes.length || f.shape_truncated))) throw 0;
  if (!['raw_frame', 'known_header_payload', 'unavailable'].includes(f.known_paths_basis) ||
    !['READY', 'INPUT_UNAVAILABLE', 'COMPRESSION_UNVERIFIED', 'DECOMPRESSION_UNVERIFIED', 'DECOMPRESSED_LIMIT'].includes(f.known_paths_status) ||
    (f.known_paths_status === 'READY') !== (f.known_paths_basis !== 'unavailable') ||
    !Array.isArray(f.known_paths) || f.known_paths.length !== PATHS.length) throw 0;
  for (let p = 0; p < PATHS.length; p++) {
    const row = f.known_paths[p], numbers = PATHS[p].split('/').map(Number);
    if (!exact(row, ['path', 'levels']) || row.path !== PATHS[p] || !Array.isArray(row.levels) || row.levels.length !== 4) throw 0;
    let stopped = f.known_paths_status !== 'READY';
    for (let i = 0; i < numbers.length; i++) {
      const level = row.levels[i];
      if (!exact(level, ['field_number', 'found_count', 'parse_status']) || level.field_number !== numbers[i] ||
        !integer(level.found_count, 4096) || !PATH_LEVEL_STATUS.has(level.parse_status) ||
        (stopped && (level.parse_status !== 'NOT_ATTEMPTED' || level.found_count !== 0)) ||
        (!stopped && level.parse_status === 'NOT_ATTEMPTED')) throw 0;
      if (['MATCHED', 'FIELD_WIRE_UNVERIFIED'].includes(level.parse_status) && level.found_count !== 1) throw 0;
      if (level.parse_status === 'DUPLICATE_FIELD' && level.found_count < 2) throw 0;
      if (!['MATCHED', 'FIELD_WIRE_UNVERIFIED', 'DUPLICATE_FIELD'].includes(level.parse_status) && level.found_count !== 0) throw 0;
      if (level.parse_status !== 'MATCHED') stopped = true;
    }
  }
  const eight = f.structural_root_field8;
  if (!exact(eight, ['found_count', 'gzip_magic', 'zlib_magic', 'utf8_json']) || !integer(eight.found_count, 4096) ||
    !['gzip_magic', 'zlib_magic', 'utf8_json'].every(k => typeof eight[k] === 'boolean') ||
    eight.found_count > f.root_field_count || (!eight.found_count && (eight.gzip_magic || eight.zlib_magic || eight.utf8_json)) ||
    (!f.root_tlv_valid && eight.found_count)) throw 0;
  if (value.status === 'UNVERIFIED') { if (value.candidate !== null) throw 0; return value; }
  const c = value.candidate;
  if (!exact(c, ['client_message_id', 'shop_id', 'sender_role', 'security_conversation_id',
    'security_biz_conversation_id', 'wire_type', 'content']) || value.diagnostics.length ||
    !['client_message_id', 'shop_id', 'security_conversation_id', 'security_biz_conversation_id'].every(k =>
      typeof c[k] === 'string' && c[k].length > 0 && c[k].length <= 256 && c[k].trim() === c[k] && !/[\x00-\x20\x7f]/.test(c[k])) ||
    c.sender_role !== '1' || c.wire_type !== 'text' || c.security_conversation_id !== c.security_biz_conversation_id ||
    typeof c.content !== 'string' || !c.content.trim() || Buffer.byteLength(c.content, 'utf8') > 16000) throw 0;
  return value;
}
function response(localSequence, reason, result = null) {
  return {schema_version: 1, sequence: localSequence, status: result === null ? 'REJECTED' : 'INSPECTED', reason,
    private_payload: true, metadata: result === null ? null : publicView(result), private_candidate: result === null ? null : result.candidate};
}

function processLine(bytes, tooLong) {
  if (tooLong) return response(null, 'LINE_LIMIT');
  let request;
  try { request = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(bytes)); }
  catch (_) { return response(null, 'JSON_INVALID'); }
  const seq = object(request) && sequence(request.sequence) ? request.sequence : null;
  if (!exact(request, ['schema_version', 'sequence', 'payload_base64']) || request.schema_version !== 1 ||
      seq === null || typeof request.payload_base64 !== 'string') return response(seq, 'REQUEST_INVALID');
  const encoded = request.payload_base64;
  if (encoded.length > MAX_BASE64) return response(seq, 'FRAME_LIMIT');
  if (encoded.length % 4 || /[^A-Za-z0-9+/=]/.test(encoded)) return response(seq, 'BASE64_INVALID');
  let input;
  try {
    input = Buffer.from(encoded, 'base64');
    if (input.length > MAX_FRAME) return response(seq, 'FRAME_LIMIT');
    if (input.toString('base64') !== encoded) return response(seq, 'BASE64_INVALID');
    return response(seq, 'NONE', checkedPrivateResult(inspect(input)));
  } catch (_) {
    return response(seq, 'INSPECTION_FAILED');
  } finally {
    if (input) input.fill(0);
  }
}

// Bound an unterminated line before parsing. Honor stdout backpressure instead
// of accumulating a queue of parsed frames or metadata responses.
let pieces = [], length = 0, dropping = false, paused = false, pending = null, ended = false;
function append(chunk) {
  if (dropping) return;
  if (length + chunk.length > MAX_LINE) {
    pieces = []; length = 0; dropping = true;
  } else if (chunk.length) {
    pieces.push(chunk); length += chunk.length;
  }
}
function emitLine() {
  const value = processLine(dropping ? null : Buffer.concat(pieces, length), dropping);
  pieces = []; length = 0; dropping = false;
  if (!process.stdout.write(JSON.stringify(value) + '\n')) {
    paused = true;
    process.stdin.pause();
  }
}
function consume(chunk) {
  let start = 0;
  while (start < chunk.length && !fatal) {
    const end = chunk.indexOf(10, start);
    if (end < 0) { append(chunk.subarray(start)); break; }
    append(chunk.subarray(start, end));
    emitLine();
    start = end + 1;
    if (paused) { pending = chunk.subarray(start); return; }
  }
}
function finishInput() {
  if (ended && !paused && !pending && (length || dropping)) emitLine();
}
if (!fatal) {
  process.stdin.on('data', consume);
  process.stdin.on('end', () => { ended = true; finishInput(); });
  process.stdout.on('drain', () => {
    paused = false;
    const rest = pending;
    pending = null;
    if (rest && rest.length) consume(rest);
    finishInput();
    if (!paused && !ended && !fatal) process.stdin.resume();
  });
}
