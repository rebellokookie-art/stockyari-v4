import test from 'node:test';
import assert from 'node:assert/strict';
import { backendOrigin, quotePrice } from '../src/market.js';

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
