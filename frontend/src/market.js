export function quotePrice(quote, currency = true) {
  if (!quote || !['LIVE', 'DELAYED', 'CACHED', 'DEMO_SAMPLE', 'SAMPLE'].includes(quote.status)
      || !Number.isFinite(quote.ltp) || quote.ltp <= 0) return '—';
  return (currency ? '₹' : '') + quote.ltp.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export function backendOrigin(value) {
  if (!value.trim()) return '';
  const url = new URL(value.trim());
  const local = ['localhost', '127.0.0.1', '10.0.2.2'].includes(url.hostname);
  if ((url.protocol !== 'https:' && !(local && url.protocol === 'http:')) || url.username || url.password || url.search || url.hash) {
    throw new Error('Enter an HTTPS backend URL without credentials or query parameters.');
  }
  return url.href.replace(/\/+$/, '');
}

/** Backend timestamp as Indian time. Releases before V5 stored UTC without an offset. */
export function formatTime(value) {
  if (!value) return '';
  const date = new Date(/(Z|[+-]\d\d:\d\d)$/.test(value) ? value : `${value}Z`);
  if (Number.isNaN(date.getTime())) return value;
  return `${date.toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })} IST`;
}
