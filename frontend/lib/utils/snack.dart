// lib/utils/snack.dart
// Show a SnackBar without queueing: Flutter queues SnackBars, so tapping a
// button five times showed five messages one after another (~4 s each).
// replaceSnackBar() drops the queue and the current message first, so only
// the latest message is on screen.
import 'package:flutter/material.dart';

extension ReplaceSnackBar on ScaffoldMessengerState {
  ScaffoldFeatureController<SnackBar, SnackBarClosedReason> replaceSnackBar(
      SnackBar snackBar) {
    clearSnackBars();
    return showSnackBar(snackBar);
  }
}
