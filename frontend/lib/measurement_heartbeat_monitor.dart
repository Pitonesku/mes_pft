// lib/measurement_heartbeat_monitor.dart
// Auto-measurement monitor for the operator tablet.
//
// While a shift is open the monitor polls the server's measurement-heartbeat
// endpoint every 60 seconds. Two alarm flavours are supported (both driven by
// per-machine settings):
//
//   * "mismatch" - station measurements ARE arriving but under an order number
//     that matches no run of the open shift (wrong order number typed on the
//     measuring station). On by default, opt-out per machine in Settings.
//   * "stale"    - no station measurement at all for longer than the configured
//     interval (station/network down). Opt-in per machine
//     (auto_measurement_alarm_minutes).
//
// Acknowledge closes the alarm and snoozes the check - the operator never has
// to wait for a measurement to appear (a network problem must not lock them
// out). The next poll re-evaluates the status.
import 'dart:async';

import 'package:audioplayers/audioplayers.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'api_service.dart';
import 'utils/logger.dart';

class MeasurementHeartbeatMonitor extends ChangeNotifier {
  MeasurementHeartbeatMonitor._();
  static final MeasurementHeartbeatMonitor instance =
      MeasurementHeartbeatMonitor._();

  static const Duration pollInterval = Duration(seconds: 60);
  static const int defaultSnoozeMinutes = 15;

  final AudioPlayer _audio = AudioPlayer();

  Timer? _pollTimer;
  Timer? _alarmTimer;
  int? _machineId;
  bool _alarming = false;
  DateTime? _snoozeUntil;
  String _status = 'ok';
  String? _openMo;
  int _mismatchCount = 0;
  int _snoozeMinutes = defaultSnoozeMinutes;

  bool get alarming => _alarming;
  String get status => _status;
  String? get openMo => _openMo;
  int get mismatchCount => _mismatchCount;
  int get snoozeMinutes => _snoozeMinutes;

  /// Arm while a shift is open on [machineId]; pass null to disarm.
  void arm(int? machineId) {
    _pollTimer?.cancel();
    _pollTimer = null;
    _stopAlarm();
    _alarming = false;
    _snoozeUntil = null;
    _machineId = machineId;
    if (machineId == null) {
      _status = 'ok';
      AppLog.i('[Heartbeat] disarmed');
      notifyListeners();
      return;
    }
    AppLog.i('[Heartbeat] armed machine=$machineId');
    unawaited(_poll());
    _pollTimer = Timer.periodic(pollInterval, (_) => unawaited(_poll()));
  }

  void disarm() => arm(null);

  /// Acknowledge: close the alarm and snooze re-firing for the staleness
  /// interval (or the default when the staleness timer is not configured).
  void acknowledge() {
    _stopAlarm();
    _alarming = false;
    _snoozeUntil =
        DateTime.now().add(Duration(minutes: _snoozeMinutes));
    AppLog.i('[Heartbeat] acknowledged, snooze $_snoozeMinutes min -> $_snoozeUntil');
    notifyListeners();
  }

  Future<void> _poll() async {
    final id = _machineId;
    if (id == null) return;
    final hb = await ApiService.fetchMeasurementHeartbeat(id);
    if (hb == null || _machineId != id) return; // network blip: keep previous state
    final status = hb['status']?.toString() ?? 'ok';
    _status = status;
    _openMo = hb['open_mo']?.toString();
    _mismatchCount = (hb['recent_mismatch_count'] is num)
        ? (hb['recent_mismatch_count'] as num).toInt()
        : 0;
    final settings = hb['settings'] as Map? ?? {};
    final alarmMinutes = settings['auto_measurement_alarm_minutes'];
    _snoozeMinutes = (alarmMinutes is num && alarmMinutes > 0)
        ? alarmMinutes.toInt()
        : defaultSnoozeMinutes;

    if (status != 'stale' && status != 'mismatch') {
      _alarming = false;
      _snoozeUntil = null;
      notifyListeners();
      return;
    }
    if (_alarming) return; // already shown
    if (_snoozeUntil != null && DateTime.now().isBefore(_snoozeUntil!)) return;
    _alarming = true;
    AppLog.i('[Heartbeat] ALARM $status machine=$id mo=$_openMo');
    notifyListeners();
    _startAlarm();
  }

  void _startAlarm() {
    _stopAlarm();
    try {
      unawaited(_playSound());
    } catch (e) {
      AppLog.w('[Heartbeat] audio failed: $e');
    }
    // Gentle pulsing alert until acknowledged: beep + haptic every 30s.
    _alarmTimer = Timer.periodic(const Duration(seconds: 30), (_) {
      unawaited(_playSound());
      SystemSound.play(SystemSoundType.alert);
      HapticFeedback.vibrate();
    });
  }

  Future<void> _playSound() async {
    try {
      await _audio.setReleaseMode(ReleaseMode.stop);
      await _audio.play(AssetSource('sounds/alarm_beep.wav'), volume: 1.0);
    } catch (e) {
      AppLog.w('[Heartbeat] audio failed: $e');
    }
  }

  void _stopAlarm() {
    _alarmTimer?.cancel();
    _alarmTimer = null;
    try {
      _audio.stop();
    } catch (_) {}
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    _stopAlarm();
    super.dispose();
  }
}
