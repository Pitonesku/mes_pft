import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:production_app/utils/snack.dart';

void main() {
  testWidgets('replaceSnackBar shows only the latest message, no queue',
      (tester) async {
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: Builder(
          builder: (context) => ElevatedButton(
            onPressed: () {
              for (var i = 1; i <= 5; i++) {
                ScaffoldMessenger.of(context)
                    .replaceSnackBar(SnackBar(content: Text('msg $i')));
              }
            },
            child: const Text('tap'),
          ),
        ),
      ),
    ));

    await tester.tap(find.text('tap'));
    await tester.pumpAndSettle();
    expect(find.text('msg 5'), findsOneWidget);
    expect(find.text('msg 1'), findsNothing);

    // After the default 4 s duration nothing is left on screen.
    await tester.pump(const Duration(seconds: 5));
    await tester.pumpAndSettle();
    expect(find.byType(SnackBar), findsNothing);
  });
}
