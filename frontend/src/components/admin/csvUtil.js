/* Convert a JSON array to a CSV string and trigger download. */

/**
 * Escape one CSV cell and neutralize spreadsheet formula prefixes.
 * Prefixing an apostrophe prevents spreadsheet applications from evaluating
 * untrusted values as formulas when an admin opens an exported CSV.
 */
export function escapeCSVCell(value) {
  if (value === null || value === undefined) return '';
  if (typeof value === 'object') value = JSON.stringify(value);

  let text = String(value);
  if (/^[\\s\\uFEFF]*[=+\\-@]/u.test(text)) {
    text = "'" + text;
  }

  if (/[",\\r\\n]/.test(text)) {
    return '"' + text.replace(/"/g, '""') + '"';
  }
  return text;
}

export function downloadCSV(rows, filename = 'export.csv') {
  if (!rows || rows.length === 0) {
    const blob = new Blob(['\\uFEFF' + 'No data\\n'], { type: 'text/csv;charset=utf-8' });
    triggerDownload(blob, filename);
    return;
  }
  const keys = Array.from(rows.reduce((set, row) => {
    Object.keys(row || {}).forEach((key) => set.add(key));
    return set;
  }, new Set()));
  const lines = [keys.map(escapeCSVCell).join(',')];
  rows.forEach((row) => lines.push(keys.map((key) => escapeCSVCell(row[key])).join(',')));
  const blob = new Blob(['\\uFEFF' + lines.join('\\n')], { type: 'text/csv;charset=utf-8' });
  triggerDownload(blob, filename);
}

function triggerDownload(blob, filename) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
