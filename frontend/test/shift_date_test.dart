import 'package:flutter_test/flutter_test.dart';
import 'package:production_app/utils/shift_date.dart';

DateTime night(DateTime now, {DateTime? startedAt}) => shiftDateFor(
    now: now, startHour: 22, startMinute: 0, endHour: 6, endMinute: 0, startedAt: startedAt);

void main() {
  test('night shift report sent after 06:00 is dated by the start day', () {
    expect(night(DateTime(2026, 12, 16, 6, 45)), DateTime(2026, 12, 15));
  });
  test('night shift report sent at 02:30 is dated by the start day', () {
    expect(night(DateTime(2026, 12, 17, 2, 30)), DateTime(2026, 12, 16));
  });
  test('night shift report sent before midnight keeps today', () {
    expect(night(DateTime(2026, 12, 16, 23, 10)), DateTime(2026, 12, 16));
  });
  test('session start wins when recent', () {
    expect(night(DateTime(2026, 12, 16, 7, 0), startedAt: DateTime(2026, 12, 15, 21, 50)),
        DateTime(2026, 12, 15));
  });
  test('a stale session start is ignored', () {
    expect(night(DateTime(2026, 12, 16, 23, 0), startedAt: DateTime(2026, 12, 14, 21, 50)),
        DateTime(2026, 12, 16));
  });
  test('day shift is dated today', () {
    expect(shiftDateFor(now: DateTime(2026, 12, 16, 13, 50), startHour: 6, startMinute: 0,
        endHour: 14, endMinute: 0), DateTime(2026, 12, 16));
  });
}
