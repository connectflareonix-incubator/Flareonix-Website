import { escapeCSVCell } from './csvUtil';

describe('escapeCSVCell', () => {
  test.each(['=1+1', '+SUM(A1:A2)', '-1+2', '@SUM(A1)', '  =1+1', '\t@SUM(A1)'])(
    'neutralizes spreadsheet formula prefix %s',
    (value) => {
      expect(escapeCSVCell(value)).toBe("'" + value);
    }
  );

  test('preserves ordinary text', () => {
    expect(escapeCSVCell('Flareonix contact')).toBe('Flareonix contact');
  });

  test('quotes commas, quotes, and line breaks', () => {
    expect(escapeCSVCell('hello, "world"\nnext')).toBe('"hello, ""world""\nnext"');
  });

  test('neutralizes formula prefix before CSV quoting', () => {
    expect(escapeCSVCell('=1,2')).toBe('"\'=1,2"');
  });

  test('serializes object values before escaping', () => {
    expect(escapeCSVCell({ value: '=1+1' })).toBe('"{""value"":""=1+1""}"');
  });

  test('handles nullish values', () => {
    expect(escapeCSVCell(null)).toBe('');
    expect(escapeCSVCell(undefined)).toBe('');
  });
});
