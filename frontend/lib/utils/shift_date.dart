// lib/utils/shift_date.dart
// Which calendar date a production report belongs to.
//
// Convention (what the managers correct reports to): a shift is dated by the
// day it STARTED, so the night shift 22:00-06:00 started on the 15th is the
// 15th even when the report is sent at 06:45 on the 16th. Before 2.2.2+65 the
// date depended on the moment the report was sent (before/after 06:00), so
// night-shift reports came out with mixed dates and duplicates per day.

/// [now] is the local time the report is being written; [startHour]/[endHour]
/// are the shift's nominal times (HH of "22:00" etc.); [startedAt] is when the
/// operator opened the shift session, if known.
DateTime shiftDateFor({
  required DateTime now,
  required int startHour,
  required int startMinute,
  required int endHour,
  required int endMinute,
  DateTime? startedAt,
}) {
  DateTime day(DateTime d) => DateTime(d.year, d.month, d.day);

  // 1. The shift session's real start is authoritative while it is recent.
  if (startedAt != null) {
    final local = startedAt.toLocal();
    final age = now.difference(local);
    if (!age.isNegative && age < const Duration(hours: 20)) {
      return day(local);
    }
  }

  // 2. Nominal times: a shift crossing midnight belongs to the previous day
  //    until well after it ends (8 h grace for late reports).
  final crossesMidnight =
      endHour * 60 + endMinute < startHour * 60 + startMinute;
  if (crossesMidnight) {
    final endToday = DateTime(now.year, now.month, now.day, endHour, endMinute);
    if (now.isBefore(endToday.add(const Duration(hours: 8)))) {
      return day(now.subtract(const Duration(days: 1)));
    }
  }
  return day(now);
}
