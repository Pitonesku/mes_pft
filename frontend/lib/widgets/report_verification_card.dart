// lib/widgets/report_verification_card.dart
// Shared verification controls for production reports (used by the side drawer
// and the full-page report view).
import 'report_checks.dart';
import 'package:flutter/material.dart';

import '../api_service.dart';
import '../app_state.dart';
import '../features/pdf_export/order_summary_pdf.dart';
import '../models.dart';
import 'package:production_app/utils/snack.dart';

/// Chip showing the report's version status: original / edited / obsolete.
class ReportStatusChip extends StatelessWidget {
  final String status;
  const ReportStatusChip(this.status, {super.key});
  @override
  Widget build(BuildContext context) {
    final color = switch (status) {
      'edited' => Colors.orange,
      'obsolete' => Colors.red,
      _ => Colors.green,
    };
    return Chip(
      label: Text(status, style: const TextStyle(fontSize: 11, color: Colors.white)),
      backgroundColor: color,
      padding: EdgeInsets.zero,
      materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
    );
  }
}

/// Dot showing the human-in-the-loop verification status.
class ReportVerificationDot extends StatelessWidget {
  final String status;
  const ReportVerificationDot(this.status, {super.key});
  @override
  Widget build(BuildContext context) {
    final color = switch (status) {
      'approved' => Colors.green,
      'rejected' => Colors.red,
      _ => Colors.amber,
    };
    final label = switch (status) {
      'approved' => 'Approved',
      'rejected' => 'Rejected',
      _ => 'Pending verification',
    };
    return Tooltip(
      message: label,
      child: Container(
        width: 10,
        height: 10,
        decoration: BoxDecoration(color: color, shape: BoxShape.circle),
      ),
    );
  }
}

/// Full verification block: status chip + verification dot + (optionally)
/// Approve / Reject actions. Shows the editor when the report was edited.
class ReportVerificationCard extends StatefulWidget {
  final Map<String, dynamic> report;
  final bool canVerify;
  final VoidCallback? onVerified;
  const ReportVerificationCard({
    super.key,
    required this.report,
    required this.canVerify,
    this.onVerified,
  });
  @override
  State<ReportVerificationCard> createState() => _ReportVerificationCardState();
}

class _ReportVerificationCardState extends State<ReportVerificationCard> {
  bool _busy = false;

  /// Re-checks the report's CURRENT values (it may have been edited since it
  /// was sent) and asks before approving when something looks wrong.
  Future<bool> _confirmChecksBeforeApprove(int id) async {
    final messages = await ApiService.getReportChecks(id) ?? reportCheckMessages(widget.report);
    if (messages.isEmpty || !mounted) return true;
    final go = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => AlertDialog(
        icon: Icon(Icons.warning_amber_rounded, color: Colors.amber.shade700, size: 40),
        title: const Text('Check before approving'),
        content: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            for (final m in messages)
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  const Text('•  '),
                  Expanded(child: Text(m)),
                ]),
              ),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('APPROVE ANYWAY')),
          FilledButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('BACK TO REPORT')),
        ],
      ),
    );
    return go == true;
  }

  Future<void> _act(String action) async {
    final rawId = widget.report['id'];
    if (rawId == null) return;
    final id = rawId is int ? rawId : int.tryParse(rawId.toString());
    if (id == null) return;

    setState(() => _busy = true);
    if (action == 'approve' && !await _confirmChecksBeforeApprove(id)) {
      if (mounted) setState(() => _busy = false);
      return;
    }
    final result = await ApiService.verifyReport(id, action);
    if (!mounted) return;
    setState(() => _busy = false);

    final ok = result != null;
    ScaffoldMessenger.of(context).replaceSnackBar(SnackBar(
      content: Text(ok
          ? 'Report ${action == 'approve' ? 'approved' : 'rejected'}.'
          : 'Verification failed.'),
      backgroundColor: ok ? Colors.green : Colors.red,
    ));
    if (ok) {
      widget.onVerified?.call();
      // Approving the final report completes the order server-side (auto-finalize
      // uses the ReportLab fallback since no client PDF is uploaded yet). Generate
      // + upload the Flutter Order Summary now; the dispatcher re-pushes it and
      // replaces the ReportLab render on Odoo.
      if (action == 'approve' && result['order_finalized'] == true) {
        await _maybeUploadOrderSummary();
      }
    }
  }

  Future<void> _maybeUploadOrderSummary() async {
    final poNumber = widget.report['po_number']?.toString();
    if (poNumber == null || poNumber.isEmpty) return;
    PurchaseOrder? po;
    for (final p in AppData.activePOs) {
      if (p.poNumber == poNumber) {
        po = p;
        break;
      }
    }
    if (po == null || po.id == null || !po.isOdooLinked) return;

    final audit = await ApiService.getPoAudit(po.id!);
    if (audit == null) return;

    final quality = await ApiService.fetchQualityData(poId: po.id!, window: 'po');
    final qReport = (quality?['report'] as Map?)?.cast<String, dynamic>();
    final certificate = (qReport?['certificate'] as List?) ?? const [];

    final pdfBytes = await OrderSummaryPdfService.build(
      data: audit,
      po: po,
      certificate: certificate,
    );
    final filename = 'Order_Summary_${po.poNumber.replaceAll('/', '-')}.pdf';
    await ApiService.uploadOrderSummaryPdf(
      orderId: po.id!,
      pdfBytes: pdfBytes,
      filename: filename,
    );
  }

  @override
  Widget build(BuildContext context) {
    final report = widget.report;
    final status = (report['status'] ?? 'original').toString();
    final vStatus = (report['verification_status'] ?? 'pending').toString();
    final isApproved = vStatus == 'approved';
    final isRejected = vStatus == 'rejected';

    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(children: [
        ReportStatusChip(status),
        const SizedBox(width: 8),
        ReportVerificationDot(vStatus),
        const SizedBox(width: 8),
        if (report['verified_by'] != null)
          Text('by ${report['verified_by']}',
              style: const TextStyle(fontSize: 11, color: Colors.grey)),
      ]),
      ReportChecksPanel(report: report),
      if (status == 'edited' && report['edited_by'] != null) ...[
        const SizedBox(height: 6),
        Text(
          'Edited by ${report['edited_by']}'
          '${report['edited_at'] != null ? ' on ${report['edited_at']}' : ''}',
          style: const TextStyle(fontSize: 11, color: Colors.grey),
        ),
      ],
      if (widget.canVerify) ...[
        const SizedBox(height: 10),
        Row(children: [
          if (!isApproved)
            FilledButton.icon(
              onPressed: _busy ? null : () => _act('approve'),
              icon: const Icon(Icons.check, size: 16),
              label: const Text('Approve'),
              style: FilledButton.styleFrom(backgroundColor: Colors.green),
            ),
          const SizedBox(width: 8),
          if (!isRejected)
            OutlinedButton.icon(
              onPressed: _busy ? null : () => _act('reject'),
              icon: const Icon(Icons.close, size: 16),
              label: const Text('Reject'),
              style: OutlinedButton.styleFrom(foregroundColor: Colors.red),
            ),
        ]),
      ],
    ]);
  }
}
