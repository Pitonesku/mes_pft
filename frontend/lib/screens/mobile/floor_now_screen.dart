// lib/screens/mobile/floor_now_screen.dart
// "Floor now" for managers on the phone: one card per machine with the open
// shift, operator, MO, quality of the shift and alarms; tap for the shift's
// runs, manual checks, reports and the live quality charts.
// Data: GET /api/v2/floor/now and /api/v2/floor/machines/{id} (services/floor_now.py).
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../api_service.dart';
import '../../theme/app_colors.dart';
import '../web/kiosk_quality_screen.dart';

String _ago(dynamic minutes) {
  if (minutes == null) return '-';
  final m = (minutes as num).toInt();
  if (m < 60) return '$m min';
  return '${m ~/ 60}h ${(m % 60).toString().padLeft(2, '0')}';
}

String _time(dynamic iso) {
  if (iso == null) return '-';
  final dt = DateTime.tryParse(iso.toString());
  return dt == null ? '-' : DateFormat('HH:mm').format(dt.toLocal());
}

String _pct(dynamic v) => v == null ? '-' : '${(v as num).toStringAsFixed(0)}%';

MaterialColor _stateColor(Map c) {
  final alarms = (c['alarms'] as List?) ?? const [];
  if (c['state'] == 'free') return Colors.grey;
  if (alarms.isNotEmpty) return Colors.red;
  return c['state'] == 'working' ? Colors.green : Colors.amber;
}

String _stateText(Map c) {
  switch (c['state']) {
    case 'free':
      return 'Free';
    case 'working':
      return 'Working';
    default:
      return 'Shift open, no station data';
  }
}

class FloorNowScreen extends StatefulWidget {
  const FloorNowScreen({super.key});

  @override
  State<FloorNowScreen> createState() => _FloorNowScreenState();
}

class _FloorNowScreenState extends State<FloorNowScreen> {
  Map<String, dynamic>? _data;
  String? _error;
  bool _loading = true;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _load();
    _timer = Timer.periodic(const Duration(seconds: 60), (_) => _load());
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    final data = await ApiService.fetchFloorNow();
    if (!mounted) return;
    setState(() {
      _loading = false;
      if (data != null) {
        _data = data;
        _error = null;
      } else {
        _error = ApiService.lastApiDetail ?? 'Could not load';
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final machines = (_data?['machines'] as List?) ?? const [];
    return Scaffold(
      appBar: AppBar(
        title: const Text('Floor now'),
        backgroundColor: context.bar(Colors.teal.shade700),
        foregroundColor: Colors.white,
        actions: [IconButton(icon: const Icon(Icons.refresh), onPressed: _load)],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _load,
              child: ListView(
                padding: const EdgeInsets.all(12),
                children: [
                  if (_error != null)
                    Card(
                      color: context.tint(Colors.red),
                      child: Padding(
                        padding: const EdgeInsets.all(12),
                        child: Text(_error!, style: TextStyle(color: context.onTint(Colors.red))),
                      ),
                    ),
                  for (final m in machines.whereType<Map>()) _MachineCard(card: m),
                  if (_data != null)
                    Padding(
                      padding: const EdgeInsets.only(top: 8),
                      child: Text('Updated ${_time(_data!['generated_at'])} · refreshes every minute',
                          textAlign: TextAlign.center,
                          style: TextStyle(color: context.textFaint, fontSize: 12)),
                    ),
                ],
              ),
            ),
    );
  }
}

class _MachineCard extends StatelessWidget {
  final Map card;
  const _MachineCard({required this.card});

  @override
  Widget build(BuildContext context) {
    final color = _stateColor(card);
    final free = card['state'] == 'free';
    final q = (card['quality'] as Map?) ?? const {};
    final alarms = ((card['alarms'] as List?) ?? const []).map((e) => e.toString()).toList();
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(10),
        side: BorderSide(color: context.tintBorder(color), width: 1.2),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(10),
        onTap: () => Navigator.push(
          context,
          MaterialPageRoute(
            builder: (_) => FloorMachineScreen(
                machineId: card['machine_id'] as int, machineName: card['machine'].toString()),
          ),
        ),
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(children: [
                Icon(Icons.circle, size: 12, color: color.shade500),
                const SizedBox(width: 8),
                Text(card['machine'].toString(),
                    style: const TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
                if (card['is_combiner'] == true) ...[
                  const SizedBox(width: 6),
                  Text('combiner', style: TextStyle(fontSize: 12, color: context.textMuted)),
                ],
                const Spacer(),
                Text(_stateText(card), style: TextStyle(color: context.onTint(color))),
              ]),
              if (!free) ...[
                const SizedBox(height: 8),
                Text('${card['operator'] ?? '?'} · since ${_time(card['started_at'])} (${_ago(card['minutes_open'])})',
                    style: TextStyle(color: context.textStrong)),
                const SizedBox(height: 2),
                Text(
                    'MO ${card['mo_ref'] ?? '—'}'
                    '${card['product'] != null ? ' · ${card['product']}' : ''}',
                    style: TextStyle(color: context.textStrong, fontWeight: FontWeight.w600)),
                const SizedBox(height: 6),
                Wrap(spacing: 12, runSpacing: 4, children: [
                  _chip(context, 'Rods', '${q['rods_measured'] ?? 0}'),
                  _chip(context, 'PD in spec', _pct(q['pd_in_spec_pct'])),
                  _chip(context, 'Dia in spec', _pct(q['dia_in_spec_pct'])),
                  _chip(context, 'Station', '${_ago(card['minutes_since_auto'])} ago'),
                  _chip(
                      context,
                      'Manual QC',
                      card['minutes_since_manual'] == null
                          ? 'none'
                          : '${_ago(card['minutes_since_manual'])} ago'),
                ]),
                for (final a in alarms)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Row(children: [
                      Icon(Icons.warning_amber_rounded, size: 16, color: Colors.red.shade400),
                      const SizedBox(width: 4),
                      Expanded(child: Text(a, style: TextStyle(color: context.onTint(Colors.red)))),
                    ]),
                  ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _chip(BuildContext context, String label, String value) => RichText(
        text: TextSpan(style: TextStyle(color: context.textMuted, fontSize: 13), children: [
          TextSpan(text: '$label '),
          TextSpan(text: value, style: TextStyle(color: context.textStrong, fontWeight: FontWeight.w600)),
        ]),
      );
}

class FloorMachineScreen extends StatefulWidget {
  final int machineId;
  final String machineName;
  const FloorMachineScreen({super.key, required this.machineId, required this.machineName});

  @override
  State<FloorMachineScreen> createState() => _FloorMachineScreenState();
}

class _FloorMachineScreenState extends State<FloorMachineScreen> {
  Map<String, dynamic>? _d;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final d = await ApiService.fetchFloorMachine(widget.machineId);
    if (!mounted) return;
    setState(() {
      _d = d;
      _error = d == null ? (ApiService.lastApiDetail ?? 'Could not load') : null;
    });
  }

  @override
  Widget build(BuildContext context) {
    final d = _d;
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.machineName),
        backgroundColor: context.bar(Colors.teal.shade700),
        foregroundColor: Colors.white,
        actions: [IconButton(icon: const Icon(Icons.refresh), onPressed: _load)],
      ),
      body: d == null
          ? Center(child: _error == null ? const CircularProgressIndicator() : Text(_error!))
          : RefreshIndicator(onRefresh: _load, child: _body(context, d)),
    );
  }

  Widget _body(BuildContext context, Map<String, dynamic> d) {
    final q = (d['quality'] as Map?) ?? const {};
    final runs = (d['runs'] as List?) ?? const [];
    final checks = (d['checks'] as List?) ?? const [];
    final reports = (d['reports'] as List?) ?? const [];
    final alarms = ((d['alarms'] as List?) ?? const []).map((e) => e.toString()).toList();
    return ListView(
      padding: const EdgeInsets.all(14),
      children: [
        _MachineCard(card: d),
        if (d['state'] != 'free') ...[
          _section(context, 'Quality this shift'),
          _row(context, 'Rods measured', '${q['rods_measured'] ?? 0}'),
          _row(context, 'PD mean / in spec',
              '${q['pd_mean'] == null ? '-' : (q['pd_mean'] as num).toStringAsFixed(1)} · ${_pct(q['pd_in_spec_pct'])} · ${q['pd_status'] ?? '-'}'),
          _row(context, 'Diameter mean / in spec',
              '${q['dia_mean'] == null ? '-' : (q['dia_mean'] as num).toStringAsFixed(3)} · ${_pct(q['dia_in_spec_pct'])} · ${q['dia_status'] ?? '-'}'),
          _row(context, 'Triacetin (last)',
              q['triacetin_last'] == null ? '-' : '${(q['triacetin_last'] as num).toStringAsFixed(2)} %'),
          if (q['has_specs'] == false)
            Text('No quality specs for this MO: nothing to compare with.',
                style: TextStyle(color: context.onTint(Colors.orange))),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            icon: const Icon(Icons.show_chart),
            label: const Text('Live quality charts'),
            onPressed: () => Navigator.push(
              context,
              MaterialPageRoute(builder: (_) => KioskQualityScreen(initialMachine: widget.machineName)),
            ),
          ),
          _section(context, 'Orders this shift'),
          for (final r in runs.whereType<Map>())
            _row(context, 'MO ${r['mo_ref'] ?? '—'}',
                '${_time(r['started_at'])} – ${r['ended_at'] == null ? 'now' : _time(r['ended_at'])}'),
          _section(context, 'Manual QC (${checks.length})'),
          if (checks.isEmpty) Text('None this shift', style: TextStyle(color: context.textMuted)),
          for (final c in checks.whereType<Map>())
            _row(
                context,
                '${_time(c['at'])} · ${c['status'] ?? '—'}',
                [
                  if (c['weight'] != null) 'w ${c['weight']}',
                  if (c['length'] != null) 'L ${c['length']}',
                  if (c['hardness'] != null) 'H ${c['hardness']}',
                  if (c['triacetin_pct'] != null) 'TA ${(c['triacetin_pct'] as num).toStringAsFixed(2)}%',
                ].join(' · '),
                warn: c['status'] == 'FAIL'),
          _section(context, 'Reports (${reports.length})'),
          if (reports.isEmpty) Text('No report yet', style: TextStyle(color: context.textMuted)),
          for (final r in reports.whereType<Map>())
            _row(context, 'MO ${r['mo_ref'] ?? '—'}', '${r['boxes'] ?? 0} boxes · ${r['status'] ?? ''}'),
          if (alarms.isEmpty) const SizedBox(height: 12),
        ],
      ],
    );
  }

  Widget _section(BuildContext context, String title) => Padding(
        padding: const EdgeInsets.only(top: 16, bottom: 6),
        child: Text(title, style: TextStyle(fontWeight: FontWeight.bold, color: context.accent, fontSize: 15)),
      );

  Widget _row(BuildContext context, String label, String value, {bool warn = false}) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 3),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Expanded(
              flex: 5,
              child: Text(label,
                  style: TextStyle(color: warn ? context.onTint(Colors.red) : context.textMuted))),
          Expanded(
              flex: 6,
              child: Text(value,
                  textAlign: TextAlign.right,
                  style: TextStyle(
                      color: warn ? context.onTint(Colors.red) : context.textStrong,
                      fontWeight: FontWeight.w500))),
        ]),
      );
}
