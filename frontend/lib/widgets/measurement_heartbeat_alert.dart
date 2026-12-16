// lib/widgets/measurement_heartbeat_alert.dart
// Full-screen warning overlay shown when the auto-measurement monitor fires:
//
//   * mismatch - measurements arrive with a wrong order number (check the
//     order number on the measuring station);
//   * stale    - no automatic measurements for the configured interval
//     (station or network problem).
//
// "Acknowledge" closes the overlay and snoozes the check - the operator never
// has to wait for a measurement to appear.
import 'package:flutter/material.dart';

import '../measurement_heartbeat_monitor.dart';

/// Wraps the app and shows the auto-measurement warning whenever it fires.
class MeasurementHeartbeatAlert extends StatelessWidget {
  final Widget child;
  const MeasurementHeartbeatAlert({super.key, required this.child});

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: MeasurementHeartbeatMonitor.instance,
      builder: (context, _) {
        final monitor = MeasurementHeartbeatMonitor.instance;
        return Stack(children: [
          child,
          if (monitor.alarming) const Positioned.fill(child: _WarningOverlay()),
        ]);
      },
    );
  }
}

class _WarningOverlay extends StatelessWidget {
  const _WarningOverlay();

  @override
  Widget build(BuildContext context) {
    final monitor = MeasurementHeartbeatMonitor.instance;
    final mismatch = monitor.status == 'mismatch';
    return Material(
      color: Colors.orange.shade700.withValues(alpha: 0.96),
      child: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(32),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Icon(mismatch ? Icons.manage_search : Icons.wifi_off,
                  color: Colors.white, size: 96),
              const SizedBox(height: 24),
              Text(
                mismatch
                    ? 'WRONG ORDER NUMBER ON MEASURING STATION'
                    : 'NO RECENT AUTOMATIC MEASUREMENTS',
                textAlign: TextAlign.center,
                style: const TextStyle(
                    color: Colors.white,
                    fontSize: 32,
                    fontWeight: FontWeight.bold),
              ),
              const SizedBox(height: 16),
              Text(
                mismatch
                    ? 'Measurements are arriving with a different order number. '
                        'Check the order number on the measuring station - '
                        'it should match the current order'
                        '${monitor.openMo == null ? '' : ': ${monitor.openMo}'}.'
                    : 'The system has not received automatic measurements in a while. '
                        'If you did measure them, make sure the order number on the '
                        'measuring station is correct'
                        '${monitor.openMo == null ? '' : ' (current order: ${monitor.openMo})'}. '
                        'It may also be a network delay.',
                textAlign: TextAlign.center,
                style: const TextStyle(color: Colors.white, fontSize: 18),
              ),
              const SizedBox(height: 32),
              FilledButton.icon(
                style: FilledButton.styleFrom(
                  backgroundColor: Colors.white,
                  foregroundColor: Colors.orange.shade800,
                  padding:
                      const EdgeInsets.symmetric(horizontal: 40, vertical: 20),
                ),
                onPressed: monitor.acknowledge,
                icon: const Icon(Icons.check_circle_outline, size: 28),
                label: const Text('Acknowledge',
                    style:
                        TextStyle(fontSize: 22, fontWeight: FontWeight.bold)),
              ),
            ]),
          ),
        ),
      ),
    );
  }
}
