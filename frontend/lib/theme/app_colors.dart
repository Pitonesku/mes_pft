// lib/theme/app_colors.dart
// Theme-aware replacements for the hard-coded colours used on the tablet
// screens (white panels, grey fills, black text, deep-purple accents), so the
// same widget reads well in both light and dark mode.
import 'package:flutter/material.dart';

extension AppColors on BuildContext {
  ColorScheme get _cs => Theme.of(this).colorScheme;

  bool get isDark => Theme.of(this).brightness == Brightness.dark;

  /// Brand accent for titles, icons and outlines (deepPurple in light mode,
  /// a lighter lavender in dark mode so it keeps contrast on dark surfaces).
  Color get accent => isDark ? const Color(0xFFB9A6F2) : Colors.deepPurple;

  /// Filled buttons / app bars: stays deepPurple in both modes (white text).
  Color get accentStrong => isDark ? const Color(0xFF5B3FB0) : Colors.deepPurple;

  /// Card / panel background (was Colors.white).
  Color get panel => isDark ? _cs.surfaceContainer : Colors.white;

  /// Slightly recessed background (was Colors.grey[50] / grey[100]).
  Color get panelMuted => isDark ? _cs.surfaceContainerLow : Colors.grey.shade100;

  /// Disabled / hidden / locked fill (was Colors.grey[200]).
  Color get fillDisabled => isDark ? _cs.surfaceContainerHighest : Colors.grey.shade200;

  /// Table header background (was Colors.grey.shade100 / 0xFFF0F0F0).
  Color get headerFill => isDark ? _cs.surfaceContainerHigh : Colors.grey.shade100;

  /// Thin borders and table lines (was Colors.grey[300] / black12).
  Color get hairline => isDark ? _cs.outlineVariant : Colors.grey.shade300;

  /// Primary text (was Colors.black / black87).
  Color get textStrong => isDark ? _cs.onSurface : Colors.black87;

  /// Secondary text and icons (was Colors.black54).
  Color get textMuted => isDark ? _cs.onSurfaceVariant : Colors.black54;

  /// Faint text (was Colors.black38).
  Color get textFaint => isDark ? _cs.outline : Colors.black38;

  /// Pale status background (was c.shade50 / c.shade100).
  Color tint(MaterialColor c, {bool strong = false}) => isDark
      ? c.shade400.withValues(alpha: strong ? 0.28 : 0.16)
      : (strong ? c.shade100 : c.shade50);

  /// Border for a tinted box (was c.shade300).
  Color tintBorder(MaterialColor c) =>
      isDark ? c.shade400.withValues(alpha: 0.55) : c.shade300;

  /// Text on a tinted box (was c.shade800 / c.shade900).
  Color onTint(MaterialColor c) => isDark ? c.shade200 : c.shade900;

  /// Dark header colours (red[800], blue[800], blueGrey[800], orange[800])
  /// are fine in both modes; this just tones them down a bit in dark mode.
  Color bar(Color c) => isDark ? Color.lerp(c, Colors.black, 0.25)! : c;
}
