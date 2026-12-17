// lib/widgets/report_checks.dart
// Plausibility warnings on a production report (server: report_checks.py).
// The manager sees them in the report next to Approve; lists show an icon.
import 'dart:convert';
import 'package:flutter/material.dart';
import '../theme/app_colors.dart';

/// Parses report['plausibility_checks'] (JSON string or list) into messages.
List<String> reportCheckMessages(Map<String, dynamic> report) {
  dynamic raw = report['plausibility_checks'];
  if (raw is String && raw.trim().isNotEmpty) {
    try {
      raw = jsonDecode(raw);
    } catch (_) {
      return const [];
    }
  }
  if (raw is! List) return const [];
  return [
    for (final c in raw)
      if (c is Map && (c['message'] ?? '').toString().isNotEmpty) c['message'].toString(),
  ];
}

class ReportChecksPanel extends StatelessWidget {
  final Map<String, dynamic> report;
  const ReportChecksPanel({super.key, required this.report});

  @override
  Widget build(BuildContext context) {
    final messages = reportCheckMessages(report);
    if (messages.isEmpty) return const SizedBox.shrink();
    final confirmed = report['checks_acknowledged'] == true;
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(top: 10),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: context.tint(Colors.amber),
        border: Border.all(color: context.tintBorder(Colors.amber)),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Icon(Icons.warning_amber_rounded, size: 18, color: context.onTint(Colors.orange)),
          const SizedBox(width: 6),
          Text('Attention: please check before approving',
              style: TextStyle(fontWeight: FontWeight.bold, color: context.onTint(Colors.orange))),
        ]),
        const SizedBox(height: 6),
        for (final m in messages)
          Padding(
            padding: const EdgeInsets.only(bottom: 4),
            child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              const Text('•  '),
              Expanded(child: Text(m, style: const TextStyle(fontSize: 13))),
            ]),
          ),
        if (confirmed)
          Padding(
            padding: const EdgeInsets.only(top: 2),
            child: Text('The operator saw these warnings and confirmed the values.',
                style: TextStyle(fontSize: 12, fontStyle: FontStyle.italic, color: context.textMuted)),
          ),
      ]),
    );
  }
}

/// Small amber icon for report lists; nothing when the report has no warnings.
class ReportChecksIcon extends StatelessWidget {
  final Map<String, dynamic> report;
  const ReportChecksIcon({super.key, required this.report});

  @override
  Widget build(BuildContext context) {
    final messages = reportCheckMessages(report);
    if (messages.isEmpty) return const SizedBox.shrink();
    return Tooltip(
      message: messages.join('\n'),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 4),
        child: Icon(Icons.warning_amber_rounded, size: 18, color: Colors.amber.shade700),
      ),
    );
  }
}
