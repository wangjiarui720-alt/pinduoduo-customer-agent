'use strict';
// Private RAM candidate only. No official identity, queue, database or sender.
const zlib = require('node:zlib');
const {inspectBinaryMetadata, LIMITS, PATHS} = require('./reception_binary_metadata.cjs');
const UTF8 = new TextDecoder('utf-8', {fatal: true});
const REQUIRED = Object.freeze(['s:client_message_id', 'shop_id', 'sender_role',
  'security_conversation_id', 'security_biz_conversation_id', 'type']);
const CODES = Object.freeze(['METADATA_UNVERIFIED', 'COMPRESSION_UNVERIFIED', 'DECOMPRESSION_UNVERIFIED',
  'DECOMPRESSED_LIMIT', 'OPERATION_LIMIT', 'FIELD_LIMIT', 'PROTOBUF_INVALID', 'PROTOBUF_WIRE_UNVERIFIED',
  'DUPLICATE_PATH_FIELD', 'MULTIPLE_PATHS_UNVERIFIED', 'CONTENT_UNVERIFIED', 'DUPLICATE_CONTENT',
  'METADATA_LIMIT', 'METADATA_ENTRY_UNVERIFIED', 'DUPLICATE_METADATA_KEY', 'METADATA_VALUE_UNVERIFIED',
  'REQUIRED_METADATA_MISSING', 'IDENTITY_UNVERIFIED', 'CONVERSATION_CONFLICT', 'ROLE_UNVERIFIED',
  'TYPE_UNVERIFIED', 'READ_FAILED']);
const RESULTS = new WeakSet();
function frozen(value) {
  if (value && typeof value === 'object' && !Object.isFrozen(value)) {
    for (const item of Object.values(value)) frozen(item);
    Object.freeze(value);
  }
  return value;
}
function finish(value) { frozen(value); RESULTS.add(value); return value; }
const identifier = value => typeof value === 'string' && value.length > 0 && value.length <= 256 &&
  value.trim() === value && !/[\x00-\x20\x7f]/.test(value) && !['none', 'null', 'undefined', 'unknown', '0', '-1'].includes(value.toLowerCase());

function rawFormatMetadata(input, header) {
  const out = {layer: 'raw_frame', available: Buffer.isBuffer(input) && input.length <= LIMITS.frame,
    root_tlv_valid: false, root_field_count: 0, root_field_shapes: [], shape_truncated: false,
    utf8_json: false, gzip_magic: false, zlib_magic: false,
    known_paths_basis: 'unavailable', known_paths_status: 'INPUT_UNAVAILABLE',
    known_paths: PATHS.map(path => ({path: path.join('/'), levels: path.map(field_number =>
      ({field_number, found_count: 0, parse_status: 'NOT_ATTEMPTED'}))})),
    structural_root_field8: {found_count: 0, gzip_magic: false, zlib_magic: false, utf8_json: false}};
  if (!out.available) return out;
  // This diagnostic pass shares one budget across the raw root and both known
  // paths. It never supplies data or eligibility to the private candidate pass.
  const budget = {fields: 0, operations: 0}, parsed = new WeakMap();
  const tick = n => { budget.operations += n; if (budget.operations > LIMITS.operations) throw 'OPERATION_LIMIT'; };
  function magic(bytes) {
    tick(bytes.length);
    let utf8_json = false;
    try { JSON.parse(UTF8.decode(bytes)); utf8_json = true; } catch (_) { /* Boolean only. */ }
    return {gzip_magic: bytes.length >= 2 && bytes[0] === 0x1f && bytes[1] === 0x8b,
      zlib_magic: bytes.length >= 2 && (bytes[0] & 15) === 8 && (bytes[0] >> 4) <= 7 && ((bytes[0] << 8) | bytes[1]) % 31 === 0,
      utf8_json};
  }
  Object.assign(out, magic(input));
  function number(bytes, state) {
    let value = 0n;
    for (let n = 0; n < 10; n++) {
      tick(1);
      if (state.at >= bytes.length) throw 'PROTOBUF_INVALID';
      const byte = bytes[state.at++];
      if (n === 9 && byte > 1) throw 'PROTOBUF_INVALID';
      value |= BigInt(byte & 127) << BigInt(7 * n);
      if (!(byte & 128)) return value;
    }
    throw 'PROTOBUF_INVALID';
  }
  function fields(bytes) {
    const prior = parsed.get(bytes);
    if (prior) { if (prior.error) throw prior.error; return prior.fields; }
    const values = [], state = {at: 0};
    try {
      while (state.at < bytes.length) {
        tick(1);
        if (++budget.fields > LIMITS.fields) throw 'FIELD_LIMIT';
        const tag = number(bytes, state), field = Number(tag >> 3n), wire = Number(tag & 7n);
        if (!field || field > 536870911) throw 'PROTOBUF_INVALID';
        let data = null;
        if (wire === 0) number(bytes, state);
        else if (wire === 1 || wire === 5) {
          const length = wire === 1 ? 8 : 4;
          if (bytes.length - state.at < length) throw 'PROTOBUF_INVALID';
          state.at += length;
        } else if (wire === 2) {
          const length = number(bytes, state);
          if (length > BigInt(bytes.length - state.at)) throw 'PROTOBUF_INVALID';
          data = bytes.subarray(state.at, state.at + Number(length));
          state.at += Number(length);
        } else throw 'PROTOBUF_WIRE_UNVERIFIED';
        values.push({number: field, wire, data});
      }
      parsed.set(bytes, {fields: values});
      return values;
    } catch (error) { parsed.set(bytes, {error}); throw error; }
  }
  try {
    const root = fields(input), shapes = new Map();
    for (const {number: field, wire} of root) {
      const key = field + ':' + wire;
      if (shapes.has(key)) shapes.get(key).count++;
      else if (shapes.size < 16) shapes.set(key, {field_number: field, wire_type: wire, count: 1});
      else out.shape_truncated = true;
    }
    out.root_tlv_valid = true;
    out.root_field_count = root.length;
    out.root_field_shapes = [...shapes.values()];
    // Structural raw root field 8 only. Magic/JSON booleans do not authorize a
    // decoder, decompression, a business path, or any identity interpretation.
    const hits = root.filter(field => field.number === 8 && field.wire === 2);
    const flags = {found_count: hits.length, gzip_magic: false, zlib_magic: false, utf8_json: false};
    for (const hit of hits) {
      const value = magic(hit.data);
      for (const key of ['gzip_magic', 'zlib_magic', 'utf8_json']) flags[key] ||= value[key];
    }
    out.structural_root_field8 = flags;
  } catch (_) {
    out.root_tlv_valid = false; out.root_field_count = 0; out.root_field_shapes = [];
    out.shape_truncated = false;
  }
  let payload = input;
  out.known_paths_basis = header.heuristic_recognized ? 'known_header_payload' : 'raw_frame';
  out.known_paths_status = 'READY';
  if (header.compression_code !== null && ![0, 2, 3].includes(header.compression_code)) {
    out.known_paths_basis = 'unavailable'; out.known_paths_status = 'COMPRESSION_UNVERIFIED'; return out;
  }
  if (header.heuristic_recognized) payload = input.subarray(header.payload_offset);
  try {
    if (header.compression_code === 2) payload = zlib.inflateSync(payload, {maxOutputLength: LIMITS.inflated});
    else if (header.compression_code === 3) payload = zlib.brotliDecompressSync(payload, {maxOutputLength: LIMITS.inflated});
  } catch (_) {
    out.known_paths_basis = 'unavailable'; out.known_paths_status = 'DECOMPRESSION_UNVERIFIED'; return out;
  }
  if (payload.length > LIMITS.inflated) {
    out.known_paths_basis = 'unavailable'; out.known_paths_status = 'DECOMPRESSED_LIMIT'; return out;
  }
  for (let p = 0; p < PATHS.length; p++) {
    let current = payload;
    for (let depth = 0; depth < PATHS[p].length; depth++) {
      const level = out.known_paths[p].levels[depth];
      try {
        const matches = fields(current).filter(field => field.number === level.field_number);
        level.found_count = matches.length;
        if (!matches.length) { level.parse_status = 'FIELD_NOT_FOUND'; break; }
        if (matches.length > 1) { level.parse_status = 'DUPLICATE_FIELD'; break; }
        if (matches[0].wire !== 2) { level.parse_status = 'FIELD_WIRE_UNVERIFIED'; break; }
        level.parse_status = 'MATCHED'; current = matches[0].data;
      } catch (code) {
        level.parse_status = ['PROTOBUF_INVALID', 'PROTOBUF_WIRE_UNVERIFIED', 'FIELD_LIMIT', 'OPERATION_LIMIT'].includes(code) ? code : 'PROTOBUF_INVALID';
        break;
      }
    }
  }
  return out;
}

function inspectBinaryCandidate(input) {
  const metadata = inspectBinaryMetadata(input);
  const out = {schema_version: 1, source: 'onedesk_binary_private_candidate', private_payload: true,
    readonly: true, text_exported: true, can_schedule: false, official_id_verified: false,
    status: 'UNVERIFIED', diagnostics: [], candidate: null, metadata, format: rawFormatMetadata(input, metadata.header)};
  const fail = code => { out.diagnostics = [CODES.includes(code) ? code : 'READ_FAILED']; return finish(out); };
  if (metadata.status !== 'METADATA_READ') return fail('METADATA_UNVERIFIED');
  let payload = input;
  const h = metadata.header;
  if (h.heuristic_recognized) payload = input.subarray(h.payload_offset);
  if (h.compression_code !== null && ![0, 2, 3].includes(h.compression_code)) return fail('COMPRESSION_UNVERIFIED');
  try {
    if (h.compression_code === 2) payload = zlib.inflateSync(payload, {maxOutputLength: LIMITS.inflated});
    else if (h.compression_code === 3) payload = zlib.brotliDecompressSync(payload, {maxOutputLength: LIMITS.inflated});
  } catch (_) { return fail('DECOMPRESSION_UNVERIFIED'); }
  if (payload.length > LIMITS.inflated) return fail('DECOMPRESSED_LIMIT');
  // Metadata inspection and strict extraction are separate bounded passes.
  // Neither pass searches another path or interprets an ID-like wire number.
  const budget = {fields: 0, operations: 0};
  const tick = n => { budget.operations += n; if (budget.operations > LIMITS.operations) throw 'OPERATION_LIMIT'; };
  function varint(buf, state) {
    let value = 0n;
    for (let n = 0; n < 10; n++) {
      tick(1);
      if (state.at >= buf.length) throw 'PROTOBUF_INVALID';
      const byte = buf[state.at++];
      if (n === 9 && byte > 1) throw 'PROTOBUF_INVALID';
      value |= BigInt(byte & 127) << BigInt(7 * n);
      if (!(byte & 128)) return value;
    }
    throw 'PROTOBUF_INVALID';
  }
  function fields(buf) {
    const out = [], state = {at: 0};
    while (state.at < buf.length) {
      tick(1);
      if (++budget.fields > LIMITS.fields) throw 'FIELD_LIMIT';
      const tag = varint(buf, state), number = Number(tag >> 3n), wire = Number(tag & 7n);
      if (!number || number > 536870911) throw 'PROTOBUF_INVALID';
      let data = null;
      if (wire === 0) varint(buf, state);
      else if (wire === 1 || wire === 5) {
        const n = wire === 1 ? 8 : 4;
        if (buf.length - state.at < n) throw 'PROTOBUF_INVALID';
        state.at += n;
      } else if (wire === 2) {
        const length = varint(buf, state);
        if (length > BigInt(buf.length - state.at)) throw 'PROTOBUF_INVALID';
        const n = Number(length);
        data = buf.subarray(state.at, state.at + n); state.at += n;
      } else throw 'PROTOBUF_WIRE_UNVERIFIED';
      out.push({number, wire, data});
    }
    return out;
  }
  function text(bytes, maximum) {
    if (!Buffer.isBuffer(bytes) || bytes.length > maximum) throw 'METADATA_VALUE_UNVERIFIED';
    tick(bytes.length);
    try { return UTF8.decode(bytes); } catch (_) { throw 'METADATA_VALUE_UNVERIFIED'; }
  }
  try {
    const endpoints = [];
    for (const path of PATHS) {
      let current = payload;
      for (const number of path) {
        const matches = fields(current).filter(f => f.number === number);
        if (matches.length > 1) throw 'DUPLICATE_PATH_FIELD';
        if (!matches.length || matches[0].wire !== 2) { current = null; break; }
        current = matches[0].data;
      }
      if (current !== null) endpoints.push(current);
    }
    if (endpoints.length !== 1) throw 'MULTIPLE_PATHS_UNVERIFIED';
    const endpoint = fields(endpoints[0]), contents = endpoint.filter(f => f.number === 8);
    if (contents.length > 1) throw 'DUPLICATE_CONTENT';
    if (contents.length !== 1 || contents[0].wire !== 2) throw 'CONTENT_UNVERIFIED';
    let content;
    try { content = text(contents[0].data, LIMITS.contentBytes); } catch (_) { throw 'CONTENT_UNVERIFIED'; }
    if (!content.trim()) throw 'CONTENT_UNVERIFIED';
    const entries = endpoint.filter(f => f.number === 9);
    if (entries.length > LIMITS.metadata) throw 'METADATA_LIMIT';
    const values = new Map(), seen = new Set();
    for (const entry of entries) {
      if (entry.wire !== 2) throw 'METADATA_ENTRY_UNVERIFIED';
      const pair = fields(entry.data), keys = pair.filter(f => f.number === 1), value = pair.filter(f => f.number === 2);
      if (keys.length !== 1 || keys[0].wire !== 2) throw 'METADATA_ENTRY_UNVERIFIED';
      const key = text(keys[0].data, LIMITS.keyBytes);
      if (!key) throw 'METADATA_ENTRY_UNVERIFIED';
      if (seen.has(key)) throw 'DUPLICATE_METADATA_KEY';
      seen.add(key);
      if (!REQUIRED.includes(key)) continue;
      // Only explicit UTF8 string values. Numeric variants are not silently
      // stringified into a client/conversation identity or inferred wire type.
      if (value.length !== 1 || value[0].wire !== 2) throw 'METADATA_VALUE_UNVERIFIED';
      values.set(key, text(value[0].data, 256));
    }
    if (!REQUIRED.every(k => values.has(k))) throw 'REQUIRED_METADATA_MISSING';
    const client = values.get('s:client_message_id'), shop = values.get('shop_id');
    const conversation = values.get('security_conversation_id'), businessConversation = values.get('security_biz_conversation_id');
    if (![client, shop, conversation, businessConversation].every(identifier)) throw 'IDENTITY_UNVERIFIED';
    if (conversation !== businessConversation) throw 'CONVERSATION_CONFLICT';
    if (values.get('sender_role') !== '1') throw 'ROLE_UNVERIFIED';
    if (values.get('type') !== 'text') throw 'TYPE_UNVERIFIED';
    out.candidate = {client_message_id: client, shop_id: shop, sender_role: '1', security_conversation_id: conversation,
      security_biz_conversation_id: businessConversation, wire_type: 'text', content};
    out.status = 'CANDIDATE_READ';
    return finish(out);
  } catch (code) { return fail(code); }
}

function publicCandidateMetadata(value) {
  // The private envelope is never a log record. This is the only public view.
  if (!RESULTS.has(value)) throw Error('candidate_result_unverified');
  return {schema_version: 1, source: 'onedesk_binary_candidate_metadata', readonly: true, values_redacted: true,
    can_schedule: false, official_id_verified: false, candidate_present: value.status === 'CANDIDATE_READ' && value.candidate !== null,
    status: value.status, diagnostics: [...value.diagnostics], metadata: value.metadata, format: value.format};
}

module.exports = {inspectBinaryCandidate, publicCandidateMetadata, LIMITS, PATHS};
