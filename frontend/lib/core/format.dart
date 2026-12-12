import 'package:intl/intl.dart';

final NumberFormat _money = NumberFormat('#,##0.00');
final NumberFormat _compact = NumberFormat('#,##0');

String money(num? value, {String suffix = ''}) {
  if (value == null) return '—';
  return '${_money.format(value)}${suffix.isEmpty ? '' : ' $suffix'}';
}

String compact(num? value) {
  if (value == null) return '—';
  return _compact.format(value);
}

String pct(num? value, {int digits = 2}) {
  if (value == null) return '—';
  final sign = value > 0 ? '+' : '';
  return '$sign${value.toStringAsFixed(digits)}%';
}

String score(num? value) {
  if (value == null) return '—';
  return value.toStringAsFixed(1);
}

const _months = [
  'يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو',
  'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر',
];

String dateLabel(String? iso) {
  if (iso == null || iso.isEmpty) return '—';
  try {
    final dt = DateTime.parse(iso).toLocal();
    return '${dt.day} ${_months[dt.month - 1]} ${dt.year}';
  } catch (_) {
    return iso;
  }
}

String timeAgo(String? iso) {
  if (iso == null || iso.isEmpty) return '';
  try {
    final dt = DateTime.parse(iso).toLocal();
    final diff = DateTime.now().difference(dt);
    if (diff.inMinutes < 1) return 'الآن';
    if (diff.inMinutes < 60) return 'منذ ${diff.inMinutes} دقيقة';
    if (diff.inHours < 24) return 'منذ ${diff.inHours} ساعة';
    if (diff.inDays == 1) return 'أمس';
    return 'منذ ${diff.inDays} يوم';
  } catch (_) {
    return '';
  }
}

String shortDate(String? iso) {
  if (iso == null || iso.isEmpty) return '—';
  try {
    final dt = DateTime.parse(iso).toLocal();
    return '${dt.day}/${dt.month}';
  } catch (_) {
    return iso;
  }
}
