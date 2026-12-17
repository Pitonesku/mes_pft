// lib/widgets/barcode_scan.dart
// Scan a batch number from the roll / bale / box label with the tablet camera
// (barcode or QR). Typed batch numbers were a common source of corrections
// (e.g. 9463486361 -> 94634863699).
import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

/// Opens the camera and returns the first code read, or null if cancelled.
Future<String?> scanBarcode(BuildContext context) {
  return Navigator.of(context).push<String>(
    MaterialPageRoute(fullscreenDialog: true, builder: (_) => const _ScanPage()),
  );
}

/// Camera icon for a TextField's suffixIcon: fills [controller] with the
/// scanned code. Hidden on the web (no tablet camera there).
class ScanSuffixButton extends StatelessWidget {
  final TextEditingController controller;
  final VoidCallback? onScanned;
  const ScanSuffixButton({super.key, required this.controller, this.onScanned});

  @override
  Widget build(BuildContext context) {
    if (kIsWeb) return const SizedBox.shrink();
    return IconButton(
      tooltip: 'Scan label',
      icon: const Icon(Icons.qr_code_scanner),
      onPressed: () async {
        final code = await scanBarcode(context);
        if (code != null && code.trim().isNotEmpty) {
          controller.text = code.trim();
          onScanned?.call();
        }
      },
    );
  }
}

class _ScanPage extends StatefulWidget {
  const _ScanPage();
  @override
  State<_ScanPage> createState() => _ScanPageState();
}

class _ScanPageState extends State<_ScanPage> {
  final _controller = MobileScannerController(detectionSpeed: DetectionSpeed.noDuplicates);
  bool _done = false;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _onDetect(BarcodeCapture capture) {
    if (_done) return;
    for (final b in capture.barcodes) {
      final v = b.rawValue;
      if (v != null && v.trim().isNotEmpty) {
        _done = true;
        Navigator.of(context).pop(v.trim());
        return;
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        title: const Text('Scan batch label'),
        actions: [
          IconButton(
            tooltip: 'Torch',
            icon: const Icon(Icons.flashlight_on),
            onPressed: () => _controller.toggleTorch(),
          ),
        ],
      ),
      body: Stack(children: [
        MobileScanner(controller: _controller, onDetect: _onDetect),
        Center(
          child: Container(
            width: 280,
            height: 180,
            decoration: BoxDecoration(
              border: Border.all(color: Colors.white70, width: 2),
              borderRadius: BorderRadius.circular(12),
            ),
          ),
        ),
        const Positioned(
          left: 0, right: 0, bottom: 40,
          child: Text('Point the camera at the barcode or QR code on the label',
              textAlign: TextAlign.center,
              style: TextStyle(color: Colors.white, fontSize: 16)),
        ),
      ]),
    );
  }
}
