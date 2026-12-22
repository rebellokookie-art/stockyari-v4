import test from 'node:test';
import assert from 'node:assert/strict';
import { backendOrigin, formatTime, quotePrice } from '../src/market.js';

test('missing, invalid and unavailable quotes never render a zero or stale price', () => {
  assert.equal(quotePrice(null), '—');
  assert.equal(quotePrice({status: 'UNAVAILABLE', ltp: 100}), '—');
  assert.equal(quotePrice({status: 'LIVE', ltp: NaN}), '—');
  assert.equal(quotePrice({status: 'LIVE', ltp: 0}), '—');
  assert.equal(quotePrice({status: 'DELAYED', ltp: 123456}), '₹1,23,456.00');
});

test('remote API settings require HTTPS and preserve path prefixes', () => {
  assert.equal(backendOrigin(' https://example.com/trading/ '), 'https://example.com/trading');
  assert.equal(backendOrigin(''), '');
  assert.equal(backendOrigin('http://localhost:8000'), 'http://localhost:8000');
  assert.throws(() => backendOrigin('http://example.com'));
  assert.throws(() => backendOrigin('https://example.com?key=foo'));
});

test('backend times are shown in Indian time, with or without an offset', () => {
  assert.match(formatTime('2026-12-22T10:29:51.302366+05:30'), /22 Dec,? 10:29:51 IST/);
  assert.match(formatTime('2026-12-22T04:59:51.302366'), /22 Dec,? 10:29:51 IST/);
  assert.equal(formatTime(null), '');
  assert.equal(formatTime('not a time'), 'not a time');
});
