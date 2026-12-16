// lib/theme/theme_mode_button.dart
// Light / Dark / System switch for every user (login screen, web sidebar,
// About screen). The choice is stored per device by ThemeController.
import 'package:flutter/material.dart';
import 'theme_controller.dart';

IconData themeModeIcon(ThemeMode mode) => switch (mode) {
      ThemeMode.light => Icons.light_mode_outlined,
      ThemeMode.dark => Icons.dark_mode_outlined,
      ThemeMode.system => Icons.brightness_auto_outlined,
    };

String themeModeLabel(ThemeMode mode) => switch (mode) {
      ThemeMode.light => 'Light',
      ThemeMode.dark => 'Dark',
      ThemeMode.system => 'System',
    };

/// Compact icon button that opens a Light / Dark / System menu.
class ThemeModeButton extends StatelessWidget {
  const ThemeModeButton({super.key, this.color});

  final Color? color;

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: ThemeController.instance,
      builder: (context, _) {
        final current = ThemeController.instance.mode;
        return PopupMenuButton<ThemeMode>(
          tooltip: 'Theme: ${themeModeLabel(current)}',
          icon: Icon(themeModeIcon(current), color: color),
          initialValue: current,
          onSelected: ThemeController.instance.setMode,
          itemBuilder: (_) => [
            for (final m in ThemeMode.values)
              PopupMenuItem(
                value: m,
                child: Row(children: [
                  Icon(themeModeIcon(m), size: 20),
                  const SizedBox(width: 12),
                  Text(themeModeLabel(m)),
                  if (m == current) ...[
                    const Spacer(),
                    const Icon(Icons.check, size: 18),
                  ],
                ]),
              ),
          ],
        );
      },
    );
  }
}

/// Full-width Light / Dark / System selector for settings-like screens.
class ThemeModeSelector extends StatelessWidget {
  const ThemeModeSelector({super.key});

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: ThemeController.instance,
      builder: (context, _) => SegmentedButton<ThemeMode>(
        segments: [
          for (final m in [ThemeMode.light, ThemeMode.dark, ThemeMode.system])
            ButtonSegment(value: m, icon: Icon(themeModeIcon(m)), label: Text(themeModeLabel(m))),
        ],
        selected: {ThemeController.instance.mode},
        onSelectionChanged: (s) => ThemeController.instance.setMode(s.first),
      ),
    );
  }
}
