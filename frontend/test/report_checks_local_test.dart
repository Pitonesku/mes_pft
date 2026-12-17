import 'package:flutter_test/flutter_test.dart';
import 'package:production_app/utils/report_checks_local.dart';
import 'package:production_app/widgets/report_checks.dart';

Map<String, dynamic> good([Map<String, dynamic> o = const {}]) => {
      'po_number': '2612/135', 'produced_rods': 2000000, 'machine_counter': 2012000,
      'machine_efficiency': 85.0, ...o,
    };

void main() {
  test('normal report: no warnings', () => expect(localReportChecks(good()), isEmpty));
  test('missing digit in rods is caught', () {
    expect(localReportChecks(good({'produced_rods': 200000})).single, contains('differ by'));
  });
  test('efficiency out of range', () {
    expect(localReportChecks(good({'machine_efficiency': 0.0})).single, contains('Efficiency'));
  });
  test('no MO', () {
    expect(localReportChecks(good({'po_number': 'Unknown'})).single, contains('No manufacturing order'));
  });
  test('stored warnings are parsed from JSON', () {
    expect(reportCheckMessages({'plausibility_checks': '[{"code":"x","message":"Check it"}]'}), ['Check it']);
    expect(reportCheckMessages({'plausibility_checks': null}), isEmpty);
  });
}
