// lib/utils/report_checks_local.dart
// Offline subset of the server's plausibility checks (report_checks.py):
// rules that need no history. Used when the server cannot be reached.

double? _num(dynamic v) =>
    v == null ? null : double.tryParse(v.toString().replaceAll(',', '.').trim());

List<String> localReportChecks(Map<String, dynamic> p) {
  final out = <String>[];
  final rods = _num(p['produced_rods']) ?? 0;
  final ctr = _num(p['machine_counter']) ?? 0;
  final eff = _num(p['machine_efficiency']);
  final mo = (p['po_number'] ?? p['mo_number'] ?? '').toString().trim();

  if (mo.isEmpty || mo == 'Unknown') out.add('No manufacturing order selected.');
  if (ctr > 0 && rods >= 50000) {
    final gap = (ctr - rods) / ctr * 100;
    if (gap.abs() > 6) {
      out.add('Machine counter ${ctr.round()} and produced rods ${rods.round()} differ by '
          '${gap >= 0 ? '+' : ''}${gap.toStringAsFixed(1)}%. '
          'Check the counter, boxes and rods per box for a missing or extra digit.');
    }
  }
  if (eff != null && rods >= 50000 && (eff < 20 || eff > 100)) {
    out.add('Efficiency ${eff.toStringAsFixed(eff % 1 == 0 ? 0 : 1)}% is outside 20-100%.');
  }
  return out;
}
