// lib/screens/web/analytics_screen.dart
// Operator Performance & Analytics (admin / supervisor / manager).
//
// Level 1: leaderboard of raw KPIs per operator (theoretical efficiency,
// waste rate, quality compliance, manual-test adherence) with a filter bar.
// Level 2: click a row -> drill-down side panel (per-MO roll-up, per-run
// rows, scrap by reason, recent events).
//
// v1 shows transparent raw metrics only - no composite scores.
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../api_service.dart';
import '../../models.dart';
import '../../widgets/resizable_panel.dart';

class AnalyticsScreen extends StatefulWidget {
  final User user;
  const AnalyticsScreen({super.key, required this.user});
  @override
  State<AnalyticsScreen> createState() => _AnalyticsScreenState();
}

class _AnalyticsScreenState extends State<AnalyticsScreen> {
  bool _loading = true;
  DateTime _from = DateTime.now().subtract(const Duration(days: 30));
  DateTime _to = DateTime.now();
  String _groupBy = 'operator';
  List<dynamic> _rows = [];
  Map<String, dynamic>? _detail;
  Map<String, dynamic>? _selected;
  bool _detailLoading = false;
  int? _sortColumn;
  bool _sortAsc = true;

  static const List<String> _groups = ['operator', 'machine', 'day', 'po', 'shift'];

  @override
  void initState() {
    super.initState();
    _load();
  }

  String _iso(DateTime d) =>
      '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _selected = null;
      _detail = null;
    });
    final raw = await ApiService.fetchOperatorAnalytics(
        startDate: _iso(_from), endDate: _iso(_to), groupBy: _groupBy);
    if (!mounted) return;
    setState(() {
      _rows = (raw?['rows'] as List? ?? []).cast<dynamic>();
      _loading = false;
    });
  }

  Future<void> _openOperator(Map<String, dynamic> group) async {
    setState(() {
      _selected = group;
      _detail = null;
      _detailLoading = true;
    });
    final operatorId = (group['key'] is num)
        ? (group['key'] as num).toInt()
        : int.tryParse('${group['key']}');
    if (operatorId == null) {
      setState(() => _detailLoading = false);
      return;
    }
    final raw = await ApiService.fetchOperatorDetail(operatorId,
        startDate: _iso(_from), endDate: _iso(_to));
    if (!mounted) return;
    setState(() {
      _detail = raw;
      _detailLoading = false;
    });
  }

  num _num(dynamic v, [num fallback = 0]) =>
      v is num ? v : (num.tryParse('$v') ?? fallback);

  String _fmt(dynamic v, {int digits = 0}) {
    final n = _num(v);
    return NumberFormat.decimalPattern().format(
        digits == 0 ? n.round() : double.parse(n.toStringAsFixed(digits)));
  }

  String _pct(dynamic v, {int digits = 1}) =>
      v == null ? '?' : '${NumberFormat('0.${'0' * digits}').format(v)}%';

  Map<String, dynamic> _totalsOf(dynamic row) =>
      ((row is Map && row['totals'] is Map) ? row['totals'] : const {}).cast<String, dynamic>();

  @override
  Widget build(BuildContext context) {
    final main = Padding(
      padding: const EdgeInsets.all(20),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('Operator Performance & Analytics',
            style: Theme.of(context).textTheme.titleLarge),
        const SizedBox(height: 4),
        Text('Raw KPIs per production run - theoretical efficiency, waste, '
            'quality compliance and manual-test adherence.',
            style: Theme.of(context).textTheme.bodySmall),
        const SizedBox(height: 16),
        _filters(),
        const SizedBox(height: 16),
        if (_loading)
          const Expanded(child: Center(child: CircularProgressIndicator()))
        else ...[
          _summary(),
          const SizedBox(height: 12),
          Expanded(child: _leaderboard()),
        ],
      ]),
    );

    if (_selected == null) return main;
    return ResizablePanelLayout(
      initialPanelWidth: 640,
      minPanelWidth: 420,
      maxPanelWidth: 1000,
      main: main,
      panel: _detailPanel(),
    );
  }

  Widget _filters() {
    return Wrap(
        spacing: 12,
        runSpacing: 8,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          OutlinedButton.icon(
            icon: const Icon(Icons.date_range, size: 18),
            label: Text('${_iso(_from)} → ${_iso(_to)}'),
            onPressed: () async {
              final range = await showDateRangePicker(
                context: context,
                firstDate: DateTime(2025),
                lastDate: DateTime.now().add(const Duration(days: 1)),
                initialDateRange: DateTimeRange(start: _from, end: _to),
              );
              if (range != null) {
                setState(() {
                  _from = range.start;
                  _to = range.end;
                });
                await _load();
              }
            },
          ),
          for (final preset in const [('7 days', 7), ('30 days', 30), ('90 days', 90)])
            TextButton(
              onPressed: () async {
                setState(() {
                  _from = DateTime.now().subtract(Duration(days: preset.$2));
                  _to = DateTime.now();
                });
                await _load();
              },
              child: Text(preset.$1),
            ),
          DropdownButton<String>(
            value: _groupBy,
            items: [
              for (final g in _groups)
                DropdownMenuItem(
                    value: g,
                    child: Text(g == 'operator'
                        ? 'By operator'
                        : g == 'machine'
                            ? 'By machine'
                            : g == 'day'
                                ? 'By day'
                                : g == 'po'
                                    ? 'By MO'
                                    : 'By shift')),
            ],
            onChanged: (v) {
              setState(() => _groupBy = v ?? 'operator');
              _load();
            },
          ),
        ]);
  }

  Widget _summary() {
    num runs = 0, rods = 0, waste = 0.0, tested = 0;
    for (final r in _rows) {
      final t = _totalsOf(r);
      runs += _num(t['runs']);
      rods += _num(t['rods_produced']);
      waste += _num(t['waste_kg']);
      tested += _num(t['rods_tested']);
    }
    Widget card(String label, String value) => Expanded(
          child: Card(
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(label, style: const TextStyle(fontSize: 12, color: Colors.grey)),
                const SizedBox(height: 4),
                Text(value,
                    style: const TextStyle(fontSize: 20, fontWeight: FontWeight.bold)),
              ]),
            ),
          ),
        );
    return Row(children: [
      card('Groups', _rows.length.toString()),
      card('Runs', '${_fmt(runs)}'),
      card('Output (rods)', _fmt(rods)),
      card('Waste (kg)',
          NumberFormat.decimalPattern().format(double.parse(waste.toStringAsFixed(1)))),
      card('Tested rods', _fmt(tested)),
    ]);
  }

  List<Map<String, dynamic>> get _sorted {
    final list = _rows.map((r) => (r as Map).cast<String, dynamic>()).toList();
    if (_sortColumn == null) return list;
    const keys = [
      'label', 'runs', 'rods_produced', 'efficiency_pct', 'waste_rate_pct',
      'quality_compliance_pct', 'manual_adherence_pct', 'reject_rate_pct',
    ];
    final key = keys[_sortColumn!];
    list.sort((a, b) {
      final tA = _totalsOf(a);
      final tB = _totalsOf(b);
      if (key == 'label') {
        final c = (a['label'] ?? '')
            .toString()
            .compareTo((b['label'] ?? '').toString());
        return _sortAsc ? c : -c;
      }
      final c = _num(tA[key]).compareTo(_num(tB[key]));
      return _sortAsc ? c : -c;
    });
    return list;
  }

  Widget _leaderboard() {
    const headers = [
      'Operator', 'Runs', 'Output', 'Efficiency', 'Waste %',
      'Quality %', 'Adherence %', 'Reject %',
    ];
    return Card(
      child: SingleChildScrollView(
        child: DataTable(
          columnSpacing: 18,
          headingRowHeight: 40,
          sortColumnIndex: _sortColumn,
          sortAscending: _sortAsc,
          columns: [
            for (var i = 0; i < headers.length; i++)
              DataColumn(
                label: Text(headers[i],
                    style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 12)),
                onSort: (c, asc) => setState(() {
                  _sortColumn = c;
                  _sortAsc = asc;
                }),
              ),
          ],
          rows: [
            for (final row in _sorted)
              DataRow(
                onSelectChanged: (_) =>
                    _groupBy == 'operator' ? _openOperator(row) : null,
                cells: [
                  DataCell(Text(row['label'] ?? '?',
                      style: const TextStyle(fontWeight: FontWeight.w600))),
                  DataCell(Text('${_num(_totalsOf(row)['runs']).round()}')),
                  DataCell(Text(_fmt(_totalsOf(row)['rods_produced']))),
                  DataCell(Text(_pct(_totalsOf(row)['efficiency_pct']))),
                  DataCell(Text(_pct(_totalsOf(row)['waste_rate_pct'], digits: 2))),
                  DataCell(Text(_pct(_totalsOf(row)['quality_compliance_pct']))),
                  DataCell(Text(_pct(_totalsOf(row)['manual_adherence_pct']))),
                  DataCell(Text(_pct(_totalsOf(row)['reject_rate_pct'], digits: 2))),
                ],
              ),
          ],
        ),
      ),
    );
  }

  // -------------------------------------------------------------------------
  // drill-down panel
  // -------------------------------------------------------------------------

  Widget _detailPanel() {
    final sel = _selected!;
    return Container(
      color: Theme.of(context).colorScheme.surface,
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 8, 8),
          child: Row(children: [
            Expanded(
              child: Text('Operator: ${sel['label'] ?? '?'}',
                  style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
            ),
            IconButton(
              icon: const Icon(Icons.close),
              onPressed: () => setState(() {
                _selected = null;
                _detail = null;
              }),
            ),
          ]),
        ),
        const Divider(height: 1),
        if (_detailLoading)
          const Expanded(child: Center(child: CircularProgressIndicator()))
        else if (_detail != null)
          Expanded(child: _detailBody(_detail!)),
      ]),
    );
  }

  Widget _detailBody(Map<String, dynamic> d) {
    final totals = (d['totals'] as Map? ?? const {}).cast<String, dynamic>();
    final byMo = (d['by_mo'] as List? ?? []).cast<Map>();
    final runs = (d['runs'] as List? ?? []).cast<Map>();
    final events = (d['events'] as List? ?? []).cast<Map>();

    Widget kv(String label, String value) => Padding(
          padding: const EdgeInsets.symmetric(vertical: 3),
          child: Row(children: [
            Expanded(child: Text(label,
                style: const TextStyle(color: Colors.grey, fontSize: 12))),
            Text(value,
                style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
          ]),
        );

    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(children: [
              kv('Runs', '${_num(totals['runs']).round()}'),
              kv('Output (rods)', _fmt(totals['rods_produced'])),
              kv('Efficiency (theoretical)', _pct(totals['efficiency_pct'])),
              kv('Waste (kg)',
                  NumberFormat.decimalPattern().format(double.parse(_num(totals['waste_kg']).toStringAsFixed(1)))),
              kv('Waste rate', _pct(totals['waste_rate_pct'], digits: 2)),
              kv('Tested / rejected rods',
                  '${_fmt(totals['rods_tested'])} / ${_fmt(totals['rods_rejected'])}'),
              kv('Quality compliance', _pct(totals['quality_compliance_pct'])),
              kv('Manual test adherence', _pct(totals['manual_adherence_pct'])),
              kv('NCRs', '${_num(totals['ncr_count']).round()}'),
            ]),
          ),
        ),
        const SizedBox(height: 12),
        const Text('By Manufacturing Order', style: TextStyle(fontWeight: FontWeight.bold)),
        const SizedBox(height: 6),
        Card(
          child: DataTable(
            columnSpacing: 14,
            columns: const [
              DataColumn(label: Text('MO', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
              DataColumn(label: Text('Runs', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
              DataColumn(label: Text('Output', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
              DataColumn(label: Text('Eff %', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
              DataColumn(label: Text('Waste %', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
              DataColumn(label: Text('Quality %', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
            ],
            rows: [
              for (final m in byMo)
                DataRow(cells: [
                  DataCell(Text('${m['mo_ref'] ?? m['po_id'] ?? '?'}')),
                  DataCell(Text('${_num((m['totals'] as Map? ?? const {})['runs']).round()}')),
                  DataCell(Text(_fmt((m['totals'] as Map? ?? const {})['rods_produced']))),
                  DataCell(Text(_pct((m['totals'] as Map? ?? const {})['efficiency_pct']))),
                  DataCell(Text(_pct((m['totals'] as Map? ?? const {})['waste_rate_pct'], digits: 2))),
                  DataCell(Text(_pct((m['totals'] as Map? ?? const {})['quality_compliance_pct']))),
                ]),
            ],
          ),
        ),
        const SizedBox(height: 12),
        const Text('Per run', style: TextStyle(fontWeight: FontWeight.bold)),
        const SizedBox(height: 6),
        Card(
          child: DataTable(
            columnSpacing: 14,
            columns: const [
              DataColumn(label: Text('Date', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
              DataColumn(label: Text('Machine', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
              DataColumn(label: Text('MO', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
              DataColumn(label: Text('Output', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
              DataColumn(label: Text('Eff %', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
              DataColumn(label: Text('Quality', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
            ],
            rows: [
              for (final r in runs)
                DataRow(cells: [
                  DataCell(Text('${r['occurred_day'] ?? '?'}')),
                  DataCell(Text('${r['machine'] ?? '?'}')),
                  DataCell(Text('${r['mo_ref'] ?? '?'}')),
                  DataCell(Text(_fmt(r['rods_produced']))),
                  DataCell(Text(_pct(r['efficiency_pct']))),
                  DataCell(Text('${r['quality_status'] ?? '—'}')),
                ]),
            ],
          ),
        ),
        if ((totals['scrap_by_reason'] as Map? ?? const {}).isNotEmpty) ...[
          const SizedBox(height: 12),
          const Text('Waste by reason (kg)', style: TextStyle(fontWeight: FontWeight.bold)),
          const SizedBox(height: 6),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final e in (totals['scrap_by_reason'] as Map).entries)
                Chip(
                  label: Text(
                      '${e.key}: ${NumberFormat.decimalPattern().format(double.parse(_num(e.value).toStringAsFixed(1)))}'),
                ),
            ],
          ),
        ],
        if (events.isNotEmpty) ...[
          const SizedBox(height: 12),
          const Text('Recent events', style: TextStyle(fontWeight: FontWeight.bold)),
          const SizedBox(height: 6),
          for (final e in events.take(20))
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 3),
              child: Row(children: [
                SizedBox(
                  width: 150,
                  child: Text(
                      (e['occurred_at'] ?? '').toString().replaceFirst('T', ' ').substring(0, 16),
                      style: const TextStyle(color: Colors.grey, fontSize: 12)),
                ),
                Expanded(
                  child: Text('${e['event_type']}',
                      style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w500)),
                ),
              ]),
            ),
        ],
      ],
    );
  }
}
