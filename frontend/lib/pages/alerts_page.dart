import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/format.dart';
import '../core/smooth_scroll.dart';
import '../core/theme.dart';
import '../state/app_state.dart';
import '../widgets/common.dart';
import '../widgets/page_header.dart';
import 'stock_detail_page.dart';

class AlertsPage extends StatefulWidget {
  const AlertsPage({super.key});

  @override
  State<AlertsPage> createState() => _AlertsPageState();
}

class _AlertsPageState extends State<AlertsPage> {
  List<dynamic> _items = const [];
  int _unread = 0;
  bool _loading = true;
  String? _error;
  bool _markingAll = false;

  bool _enabled = true;
  bool _inApp = true;
  bool _watchlistOnly = false;
  double _minScore = 65;
  final Set<String> _types = {'BUY'};
  bool _settingsReady = false;
  bool _saving = false;

  ApiClient get _api => context.read<AppState>().api;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final results = await Future.wait([
        _api.notifications(),
        _api.alertSettings(),
      ]);
      final notif = results[0];
      final settings = results[1];
      if (!mounted) return;
      setState(() {
        _items = (notif['items'] as List?) ?? const [];
        _unread = (notif['unread'] as num?)?.toInt() ?? 0;
        _enabled = settings['enabled'] as bool? ?? true;
        _inApp = settings['in_app'] as bool? ?? true;
        _watchlistOnly = settings['watchlist_only'] as bool? ?? false;
        _minScore = (settings['min_score'] as num?)?.toDouble() ?? 65;
        _types
          ..clear()
          ..addAll(
            ((settings['signal_types'] as List?) ?? const ['BUY']).map(
              (e) => e.toString(),
            ),
          );
        _settingsReady = true;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.toString();
        _loading = false;
      });
    }
  }

  Future<void> _markAllRead() async {
    if (_markingAll || !_items.any((i) => i['is_read'] == false)) return;
    setState(() => _markingAll = true);
    try {
      await context.read<AppState>().markAllRead();
      if (!mounted) return;
      setState(() {
        _items = _items
            .map((i) => {...(i as Map<String, dynamic>), 'is_read': true})
            .toList();
        _unread = 0;
      });
      _toast('تم تحديد جميع الإشعارات كمقروءة');
    } catch (e) {
      if (mounted) _toast('تعذر تحديث الإشعارات: $e');
    } finally {
      if (mounted) setState(() => _markingAll = false);
    }
  }

  Future<void> _openItem(int index) async {
    final item = _items[index] as Map<String, dynamic>;
    final app = context.read<AppState>();
    final wasUnread = item['is_read'] != true;
    if (wasUnread) {
      try {
        await app.markRead((item['id'] as num).toInt());
        if (mounted) {
          setState(() {
            _items[index] = {...item, 'is_read': true};
            _unread = (_unread - 1).clamp(0, 1 << 30);
          });
        }
      } catch (_) {
        // يظل الإشعار ظاهرًا حتى لو فشل تحديث حالة القراءة.
      }
    }
    final symbol = item['symbol'] as String?;
    if (symbol != null && mounted) {
      Navigator.of(context).push(
        MaterialPageRoute(builder: (_) => StockDetailPage(symbol: symbol)),
      );
    } else if (mounted) {
      setState(() {});
    }
  }

  Future<void> _saveSettings() async {
    if (_types.isEmpty) {
      _toast('اختر نوع إشارة واحدًا على الأقل');
      return;
    }
    setState(() => _saving = true);
    try {
      await _api.saveAlertSettings({
        'enabled': _enabled,
        'in_app': _inApp,
        'watchlist_only': _watchlistOnly,
        'min_score': _minScore.roundToDouble(),
        'signal_types': _types.toList(),
      });
      if (!mounted) return;
      _toast('تم حفظ إعدادات التنبيهات');
    } catch (e) {
      if (mounted) _toast('تعذر حفظ الإعدادات: $e');
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  void _toast(String message) {
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text(message)));
  }

  @override
  Widget build(BuildContext context) {
    final demo = context.watch<AppState>().demoMode;
    return LayoutBuilder(
      builder: (context, constraints) {
        final wide = constraints.maxWidth >= 1080;
        return SmoothScrollView(
          storageKey: 'alerts',
          padding: const EdgeInsets.all(24),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 1280),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  PageHeader(
                    title: 'التنبيهات',
                    subtitle: 'متابعة إشارات السوق الجديدة وضبط شروط وصولها.',
                    actions: [
                      OutlinedButton.icon(
                        onPressed: _markingAll || _loading
                            ? null
                            : _markAllRead,
                        icon: _markingAll
                            ? const SizedBox(
                                width: 16,
                                height: 16,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2,
                                ),
                              )
                            : const Icon(Icons.done_all, size: 18),
                        label: const Text('تحديد الكل كمقروء'),
                      ),
                    ],
                  ),
                  if (demo) ...[
                    const DemoBanner(compact: false),
                    const SizedBox(height: 16),
                  ],
                  if (_loading)
                    const Padding(
                      padding: EdgeInsets.symmetric(vertical: 80),
                      child: LoadingView(),
                    )
                  else if (_error != null)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 60),
                      child: ErrorView(message: _error!, onRetry: _load),
                    )
                  else if (wide)
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Expanded(flex: 3, child: _notificationsCard()),
                        const SizedBox(width: 16),
                        SizedBox(width: 380, child: _settingsCard()),
                      ],
                    )
                  else ...[
                    _notificationsCard(),
                    const SizedBox(height: 16),
                    _settingsCard(),
                  ],
                ],
              ),
            ),
          ),
        );
      },
    );
  }

  Widget _notificationsCard() {
    final unread = _unread;
    return AppCard(
      padding: const EdgeInsets.fromLTRB(20, 20, 20, 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SectionHeader(
            title: 'صندوق الإشعارات',
            subtitle: 'آخر الإشارات المطابقة لتفضيلاتك.',
            trailing: unread > 0
                ? Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 4,
                    ),
                    decoration: BoxDecoration(
                      color: AppColors.redSoft,
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Text(
                      '$unread غير مقروء',
                      style: const TextStyle(
                        color: AppColors.red,
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  )
                : const Text(
                    'لا جديد',
                    style: TextStyle(color: AppColors.muted, fontSize: 12),
                  ),
          ),
          if (_items.isEmpty)
            const EmptyState(
              icon: Icons.notifications_none,
              title: 'لا توجد تنبيهات بعد',
              subtitle:
                  'ستظهر هنا الإشارات الجديدة التي تطابق شروطك. جرّب تحديث بيانات السوق من صفحة الإعدادات.',
            )
          else
            Column(
              children: [
                for (var i = 0; i < _items.length; i++) ...[
                  if (i > 0) const Divider(height: 1),
                  _NotificationRow(
                    item: _items[i] as Map<String, dynamic>,
                    onTap: () => _openItem(i),
                  ),
                ],
                const SizedBox(height: 8),
              ],
            ),
        ],
      ),
    );
  }

  Widget _settingsCard() {
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const SectionHeader(
            title: 'إعدادات التنبيهات',
            subtitle: 'تطبق على جميع الإشارات الجديدة.',
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            value: _enabled,
            onChanged: _settingsReady
                ? (v) => setState(() => _enabled = v)
                : null,
            title: const Text(
              'تفعيل التنبيهات',
              style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700),
            ),
            subtitle: const Text(
              'إيقافها يمنع إنشاء أي إشعارات جديدة.',
              style: TextStyle(fontSize: 12, color: AppColors.muted),
            ),
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            value: _inApp,
            onChanged: _settingsReady
                ? (v) => setState(() => _inApp = v)
                : null,
            title: const Text(
              'إشعارات داخل التطبيق',
              style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700),
            ),
            subtitle: const Text(
              'القناة الوحيدة المتاحة حاليًا.',
              style: TextStyle(fontSize: 12, color: AppColors.muted),
            ),
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            value: _watchlistOnly,
            onChanged: _settingsReady
                ? (v) => setState(() => _watchlistOnly = v)
                : null,
            title: const Text(
              'أسهم قائمة المتابعة فقط',
              style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700),
            ),
            subtitle: const Text(
              'تجاهل إشارات الأسهم غير المضافة إلى قائمتك.',
              style: TextStyle(fontSize: 12, color: AppColors.muted),
            ),
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              const Expanded(
                child: Text(
                  'الحد الأدنى لدرجة الإشارة',
                  style: TextStyle(fontSize: 13.5),
                ),
              ),
              Text(
                _minScore.round().toString(),
                style: const TextStyle(
                  fontWeight: FontWeight.w700,
                  color: AppColors.green,
                ),
              ),
            ],
          ),
          Slider(
            value: _minScore.clamp(50, 95),
            min: 50,
            max: 95,
            divisions: 45,
            label: _minScore.round().toString(),
            onChanged: _settingsReady
                ? (v) => setState(() => _minScore = v)
                : null,
          ),
          const Text(
            'أنواع الإشارات',
            style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            children: ['BUY', 'SELL', 'HOLD'].map((type) {
              final active = _types.contains(type);
              return FilterChip(
                label: Text(actionLabel(type)),
                selected: active,
                onSelected: !_settingsReady
                    ? null
                    : (v) {
                        setState(() {
                          if (v) {
                            _types.add(type);
                          } else {
                            _types.remove(type);
                          }
                        });
                      },
                labelStyle: TextStyle(
                  color: active ? actionColor(type) : AppColors.muted,
                  fontWeight: FontWeight.w700,
                  fontSize: 12.5,
                ),
                selectedColor: actionSoftColor(type),
                checkmarkColor: actionColor(type),
                side: BorderSide(
                  color: active
                      ? actionColor(type).withValues(alpha: 0.6)
                      : AppColors.border,
                ),
              );
            }).toList(),
          ),
          const SizedBox(height: 14),
          SizedBox(
            width: double.infinity,
            child: FilledButton.icon(
              onPressed: _settingsReady && !_saving ? _saveSettings : null,
              icon: _saving
                  ? const SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.save_outlined, size: 18),
              label: const Text('حفظ الإعدادات'),
            ),
          ),
          const SizedBox(height: 10),
          const Text(
            'قنوات البريد الإلكتروني وتيليجرام مهيأة للتوسعة مستقبلًا ولم تُفعّل بعد. لا تُرسل أي أوامر تداول.',
            style: TextStyle(
              fontSize: 11.5,
              color: AppColors.muted,
              height: 1.5,
            ),
          ),
        ],
      ),
    );
  }
}

class _NotificationRow extends StatelessWidget {
  const _NotificationRow({required this.item, required this.onTap});
  final Map<String, dynamic> item;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final unread = item['is_read'] != true;
    final symbol = item['symbol'] as String?;
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(10),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 14, horizontal: 4),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Container(
              width: 38,
              height: 38,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: unread ? AppColors.greenSoft : AppColors.surfaceAlt,
                borderRadius: BorderRadius.circular(10),
              ),
              child: Icon(
                unread ? Icons.notifications_active : Icons.notifications_none,
                color: unread ? AppColors.green : AppColors.muted,
                size: 19,
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          (item['title'] as String?) ?? 'إشعار',
                          style: TextStyle(
                            fontSize: 14,
                            fontWeight: unread
                                ? FontWeight.w700
                                : FontWeight.w500,
                            color: AppColors.text,
                          ),
                        ),
                      ),
                      if (unread)
                        Container(
                          width: 8,
                          height: 8,
                          decoration: const BoxDecoration(
                            color: AppColors.green,
                            shape: BoxShape.circle,
                          ),
                        ),
                    ],
                  ),
                  if ((item['body'] as String?)?.isNotEmpty == true) ...[
                    const SizedBox(height: 4),
                    Text(
                      item['body'] as String,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12.5,
                        color: AppColors.muted,
                        height: 1.5,
                      ),
                    ),
                  ],
                  const SizedBox(height: 6),
                  Row(
                    children: [
                      Text(
                        timeAgo(item['created_at'] as String?),
                        style: const TextStyle(
                          fontSize: 11.5,
                          color: AppColors.muted,
                        ),
                      ),
                      if (symbol != null) ...[
                        const SizedBox(width: 8),
                        Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 2,
                          ),
                          decoration: BoxDecoration(
                            color: AppColors.surfaceAlt,
                            borderRadius: BorderRadius.circular(999),
                          ),
                          child: Text(
                            symbol,
                            style: const TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w700,
                              color: AppColors.blue,
                            ),
                          ),
                        ),
                        const SizedBox(width: 6),
                        const Text(
                          'عرض السهم',
                          style: TextStyle(
                            fontSize: 11.5,
                            color: AppColors.green,
                          ),
                        ),
                      ],
                    ],
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
