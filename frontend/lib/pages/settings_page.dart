import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/format.dart';
import '../core/smooth_scroll.dart';
import '../core/theme.dart';
import '../state/app_state.dart';
import '../widgets/common.dart';
import '../widgets/page_header.dart';

class SettingsPage extends StatefulWidget {
  const SettingsPage({super.key});

  @override
  State<SettingsPage> createState() => _SettingsPageState();
}

class _SettingsPageState extends State<SettingsPage> {
  bool _loading = true;
  bool _saving = false;
  bool _refreshing = false;
  String? _error;

  double _wTech = 50;
  double _wFund = 30;
  double _wNews = 20;
  double _buy = 62;
  double _sell = 40;
  double _stretch = 1.9;
  int _cooldown = 24;
  final TextEditingController _turnoverCtrl = TextEditingController(text: '5');

  ApiClient get _api => context.read<AppState>().api;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _turnoverCtrl.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final res = await _api.config();
      final cfg = Map<String, dynamic>.from(
        (res['config'] as Map?) ?? const {},
      );
      if (!mounted) return;
      setState(() {
        _wTech = ((cfg['weight_technical'] as num?)?.toDouble() ?? 0.5) * 100;
        _wFund = ((cfg['weight_fundamental'] as num?)?.toDouble() ?? 0.3) * 100;
        _wNews = ((cfg['weight_news'] as num?)?.toDouble() ?? 0.2) * 100;
        _buy = (cfg['buy_threshold'] as num?)?.toDouble() ?? 62;
        _sell = (cfg['sell_threshold'] as num?)?.toDouble() ?? 40;
        _stretch = (cfg['conviction_stretch'] as num?)?.toDouble() ?? 1.9;
        _cooldown = (cfg['cooldown_hours'] as num?)?.toInt() ?? 24;
        final turnover =
            ((cfg['min_avg_turnover'] as num?)?.toDouble() ?? 5e6) / 1e6;
        _turnoverCtrl.text = _trim(turnover);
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

  String _trim(double v) =>
      v == v.roundToDouble() ? v.round().toString() : v.toStringAsFixed(1);

  Future<void> _save() async {
    final turnoverM = double.tryParse(
      _turnoverCtrl.text.trim().replaceAll(',', ''),
    );
    if (turnoverM == null || turnoverM < 0) {
      _toast('أدخل قيمة صحيحة للحد الأدنى لقيمة التداول');
      return;
    }
    if (_wTech + _wFund + _wNews <= 0) {
      _toast('يجب أن يكون مجموع الأوزان أكبر من صفر');
      return;
    }
    if (_buy <= _sell) {
      _toast('حد الشراء يجب أن يكون أعلى من حد البيع');
      return;
    }
    setState(() => _saving = true);
    try {
      await _api.saveConfig({
        'weight_technical': _wTech / 100,
        'weight_fundamental': _wFund / 100,
        'weight_news': _wNews / 100,
        'buy_threshold': _buy,
        'sell_threshold': _sell,
        'conviction_stretch': _stretch,
        'cooldown_hours': _cooldown,
        'min_avg_turnover': (turnoverM * 1e6).round(),
      });
      if (!mounted) return;
      _toast(
        'تم حفظ الإعدادات. تُطبّق على الإشارات الجديدة عند التحديث القادم.',
      );
      await _load();
      if (mounted) await context.read<AppState>().reload();
    } catch (e) {
      if (mounted) _toast('تعذر حفظ الإعدادات: $e');
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _refresh() async {
    setState(() => _refreshing = true);
    try {
      await context.read<AppState>().refreshMarket();
      if (!mounted) return;
      _toast('تم تحديث بيانات السوق وتوليد الإشارات');
    } catch (e) {
      if (mounted) _toast('فشل التحديث: $e');
    } finally {
      if (mounted) setState(() => _refreshing = false);
    }
  }

  void _toast(String message) {
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text(message)));
  }

  @override
  Widget build(BuildContext context) {
    final app = context.watch<AppState>();
    final demo = app.demoMode;
    return LayoutBuilder(
      builder: (context, constraints) {
        final wide = constraints.maxWidth >= 1080;
        return SmoothScrollView(
          storageKey: 'settings',
          padding: const EdgeInsets.all(24),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 1240),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  PageHeader(
                    title: 'الإعدادات',
                    subtitle:
                        'ضبط أوزان التحليل، حدود الإشارات، ومصدر البيانات.',
                    actions: [
                      OutlinedButton.icon(
                        onPressed: _loading || _saving ? null : _load,
                        icon: const Icon(Icons.restart_alt, size: 18),
                        label: const Text('استعادة المحفوظ'),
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
                  else ...[
                    if (wide)
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Expanded(child: _weightsCard()),
                          const SizedBox(width: 16),
                          Expanded(child: _thresholdsCard()),
                        ],
                      )
                    else ...[
                      _weightsCard(),
                      const SizedBox(height: 16),
                      _thresholdsCard(),
                    ],
                    const SizedBox(height: 16),
                    if (wide)
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Expanded(child: _dataCard(app)),
                          const SizedBox(width: 16),
                          Expanded(child: _aboutCard(app)),
                        ],
                      )
                    else ...[
                      _dataCard(app),
                      const SizedBox(height: 16),
                      _aboutCard(app),
                    ],
                    const SizedBox(height: 18),
                    Row(
                      children: [
                        FilledButton.icon(
                          onPressed: _saving ? null : _save,
                          icon: _saving
                              ? const SizedBox(
                                  width: 16,
                                  height: 16,
                                  child: CircularProgressIndicator(
                                    strokeWidth: 2,
                                  ),
                                )
                              : const Icon(Icons.save_outlined, size: 18),
                          label: const Text('حفظ الإعدادات'),
                        ),
                        const SizedBox(width: 12),
                        const Expanded(
                          child: Text(
                            'تعديل الأوزان والحدود يغيّر تصنيف الإشارات القادمة فقط، ولا يعيد كتابة الإشارات السابقة.',
                            style: TextStyle(
                              fontSize: 12,
                              color: AppColors.muted,
                              height: 1.5,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ],
                ],
              ),
            ),
          ),
        );
      },
    );
  }

  Widget _weightsCard() {
    final total = _wTech + _wFund + _wNews;
    final safe = total <= 0 ? 1.0 : total;
    final techPct = (_wTech / safe * 100).round();
    final fundPct = (_wFund / safe * 100).round();
    final newsPct = (_wNews / safe * 100).round();

    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const SectionHeader(
            title: 'أوزان التحليل',
            subtitle: 'توزيع تأثير كل مكوّن على الدرجة الإجمالية للإشارة.',
          ),
          Row(
            children: [
              Expanded(
                flex: math.max(1, techPct),
                child: Container(
                  height: 8,
                  decoration: const BoxDecoration(color: AppColors.green),
                ),
              ),
              const SizedBox(width: 2),
              Expanded(
                flex: math.max(1, fundPct),
                child: Container(height: 8, color: AppColors.blue),
              ),
              const SizedBox(width: 2),
              Expanded(
                flex: math.max(1, newsPct),
                child: Container(height: 8, color: AppColors.amber),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 14,
            children: [
              _legend('الفني', '$techPct%', AppColors.green),
              _legend('الأساسي', '$fundPct%', AppColors.blue),
              _legend('الأخبار', '$newsPct%', AppColors.amber),
            ],
          ),
          const SizedBox(height: 10),
          _weightSlider(
            'التحليل الفني',
            _wTech,
            AppColors.green,
            (v) => setState(() => _wTech = v),
          ),
          _weightSlider(
            'التحليل الأساسي',
            _wFund,
            AppColors.blue,
            (v) => setState(() => _wFund = v),
          ),
          _weightSlider(
            'تحليل الأخبار',
            _wNews,
            AppColors.amber,
            (v) => setState(() => _wNews = v),
          ),
          const Text(
            'تُطبَّع الأوزان تلقائيًا لتساوي 100%. وبما أن مزوّد الأخبار غير مُهيأ حاليًا، يعيد المحرّك توزيع وزن الأخبار على التحليلين الفني والأساسي.',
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

  Widget _legend(String label, String value, Color color) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          width: 9,
          height: 9,
          decoration: BoxDecoration(
            color: color,
            borderRadius: BorderRadius.circular(2),
          ),
        ),
        const SizedBox(width: 5),
        Text(
          '$label $value',
          style: const TextStyle(fontSize: 12, color: AppColors.muted),
        ),
      ],
    );
  }

  Widget _weightSlider(
    String label,
    double value,
    Color color,
    ValueChanged<double> onChanged,
  ) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(label, style: const TextStyle(fontSize: 13.5)),
            ),
            Text(
              '${value.round()}%',
              style: TextStyle(
                color: color,
                fontWeight: FontWeight.w700,
                fontSize: 13,
              ),
            ),
          ],
        ),
        SliderTheme(
          data: SliderTheme.of(context).copyWith(
            activeTrackColor: color,
            thumbColor: color,
            overlayColor: color.withValues(alpha: 0.15),
          ),
          child: Slider(
            value: value.clamp(0, 100),
            min: 0,
            max: 100,
            divisions: 20,
            onChanged: onChanged,
          ),
        ),
      ],
    );
  }

  Widget _thresholdsCard() {
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const SectionHeader(
            title: 'حدود توليد الإشارات',
            subtitle:
                'الدرجة 50 محايدة. الحدود تحدد متى تصبح الإشارة شراءً أو بيعًا.',
          ),
          _thresholdSlider(
            'حد الشراء',
            _buy,
            50,
            95,
            AppColors.green,
            (v) => setState(() => _buy = v),
          ),
          _thresholdSlider(
            'حد البيع',
            _sell,
            5,
            49,
            AppColors.red,
            (v) => setState(() => _sell = v),
          ),
          const SizedBox(height: 4),
          Row(
            children: [
              const Expanded(
                child: Text('مضاعف القناعة', style: TextStyle(fontSize: 13.5)),
              ),
              Text(
                _stretch.toStringAsFixed(1),
                style: const TextStyle(
                  fontWeight: FontWeight.w700,
                  color: AppColors.blue,
                ),
              ),
            ],
          ),
          Slider(
            value: _stretch.clamp(1, 3),
            min: 1,
            max: 3,
            divisions: 20,
            label: _stretch.toStringAsFixed(1),
            onChanged: (v) => setState(() => _stretch = v),
          ),
          const Text(
            'كلما زاد، ابتعدت الدرجات عن المنطقة المحايدة وتوضّحت الإشارات.',
            style: TextStyle(
              fontSize: 11.5,
              color: AppColors.muted,
              height: 1.5,
            ),
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              const Expanded(
                child: Text(
                  'فترة التهدئة بين الإشارات المتكررة',
                  style: TextStyle(fontSize: 13.5),
                ),
              ),
              Text(
                '$_cooldown ساعة',
                style: const TextStyle(
                  fontWeight: FontWeight.w700,
                  color: AppColors.text,
                ),
              ),
            ],
          ),
          Slider(
            value: _cooldown.clamp(1, 120).toDouble(),
            min: 1,
            max: 120,
            divisions: 119,
            label: '$_cooldown ساعة',
            onChanged: (v) => setState(() => _cooldown = v.round()),
          ),
          const SizedBox(height: 6),
          TextField(
            controller: _turnoverCtrl,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            inputFormatters: [
              FilteringTextInputFormatter.allow(RegExp(r'[0-9.,]')),
            ],
            decoration: const InputDecoration(
              labelText: 'الحد الأدنى لمتوسط قيمة التداول اليومي',
              suffixText: 'مليون ج.م',
              helperText: 'تُستبعد الأسهم الأقل سيولة من توليد الإشارات.',
            ),
          ),
        ],
      ),
    );
  }

  Widget _thresholdSlider(
    String label,
    double value,
    double min,
    double max,
    Color color,
    ValueChanged<double> onChanged,
  ) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(label, style: const TextStyle(fontSize: 13.5)),
            ),
            Text(
              value.round().toString(),
              style: TextStyle(
                color: color,
                fontWeight: FontWeight.w700,
                fontSize: 13,
              ),
            ),
          ],
        ),
        SliderTheme(
          data: SliderTheme.of(context).copyWith(
            activeTrackColor: color,
            thumbColor: color,
            overlayColor: color.withValues(alpha: 0.15),
          ),
          child: Slider(
            value: value.clamp(min, max),
            min: min,
            max: max,
            divisions: (max - min).round(),
            onChanged: onChanged,
          ),
        ),
      ],
    );
  }

  Widget _dataCard(AppState app) {
    final meta = app.meta ?? const <String, dynamic>{};
    final lastUpdate = meta['last_update'] as String?;
    final lastError = meta['last_error'];
    final provider = (meta['provider'] as String?) ?? '—';
    final verification = meta['verification'];
    final verified = verification is Map && verification['available'] == true;
    final verifiedCount = verification is Map ? verification['verified'] : null;
    final verifiedTotal = verification is Map ? verification['total'] : null;
    final mismatches = verification is Map && verification['mismatches'] is List
        ? (verification['mismatches'] as List).cast<Map<String, dynamic>>()
        : const <Map<String, dynamic>>[];
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SectionHeader(
            title: 'مصدر البيانات',
            subtitle: 'كل سعر مسجّل بمصدره ووقت تحديثه.',
            trailing: _refreshing
                ? const SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : TextButton.icon(
                    onPressed: _refreshing ? null : _refresh,
                    icon: const Icon(Icons.refresh, size: 17),
                    label: const Text('تحديث الآن'),
                  ),
          ),
          InfoRow(label: 'المزوّد', value: provider.toUpperCase()),
          InfoRow(
            label: 'طبيعة البيانات',
            value: app.demoMode ? 'بيانات محاكاة (DEMO)' : 'بيانات سوقية',
            valueColor: app.demoMode ? AppColors.amber : AppColors.green,
          ),
          InfoRow(
            label: 'آخر تحديث ناجح',
            value: lastUpdate == null
                ? 'لم يتم بعد'
                : '${timeAgo(lastUpdate)} · ${dateLabel(lastUpdate)}',
          ),
          InfoRow(
            label: 'آخر يوم بيانات متاح',
            value: meta['data_end_date'] as String? ?? '—',
          ),
          InfoRow(
            label: 'تحقق مستقل من الأسعار',
            value: !app.demoMode && verified
                ? '$verifiedCount / $verifiedTotal مطابق · TradingView'
                : 'غير متاح الآن',
            valueColor: !verified
                ? AppColors.muted
                : mismatches.isEmpty
                ? AppColors.green
                : AppColors.amber,
          ),
          if (mismatches.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              'أسعار لم تتطابق مع المصدر الثاني: ${mismatches.take(4).map((m) => '${m['symbol']} (${m['deviation_pct']}%)').join('، ')}',
              style: const TextStyle(
                fontSize: 11.5,
                color: AppColors.amber,
                height: 1.6,
              ),
            ),
          ],
          InfoRow(
            label: 'آخر دورة معالجة',
            value: meta['last_cycle_ok'] == true
                ? 'ناجحة'
                : meta['last_cycle_ok'] == false
                ? 'فاشلة'
                : 'لم تُنفّذ',
            valueColor: meta['last_cycle_ok'] == true
                ? AppColors.green
                : meta['last_cycle_ok'] == false
                ? AppColors.red
                : null,
          ),
          if (lastError is Map &&
              (lastError['errors'] as List?)?.isNotEmpty == true) ...[
            const Divider(height: 22),
            Row(
              children: [
                const Icon(
                  Icons.warning_amber_rounded,
                  color: AppColors.amber,
                  size: 18,
                ),
                const SizedBox(width: 6),
                Text(
                  'أخطاء آخر مزامنة (${(lastError['errors'] as List).length})',
                  style: const TextStyle(
                    fontSize: 12.5,
                    color: AppColors.amber,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              (lastError['errors'] as List)
                  .take(3)
                  .map((e) => '• $e')
                  .join('\n'),
              style: const TextStyle(
                fontSize: 11.5,
                color: AppColors.muted,
                height: 1.6,
              ),
            ),
          ],
          const Divider(height: 22),
          Text(
            app.demoMode
                ? 'أنت في الوضع التجريبي: الأسعار والبيانات المالية محاكاة وليست من السوق المصري. عند إضافة مفاتيح مزوّد مرخّص، تعرض المنصة بيانات حقيقية تلقائيًا.'
                : provider.toLowerCase() == 'yahoo'
                ? 'الأسعار اليومية من Yahoo Finance، ويجري التحقق منها تلقائيًا مقابل TradingView (مصدران خارجيان، تأخير يصل إلى 15 دقيقة عن تداول وسيطك). مؤشرا EGX30 وEGX70 والبيانات المالية (P/E، P/B، EPS…) من TradingView. لا تتوفر أسهم EKHO و ESRS و MNHD و QNBA و ORAS. راجع وقت آخر تحديث قبل أي قرار.'
                : 'تُعرض بيانات السوق من المزوّد المرخّص. راجع طابع الوقت على كل سعر قبل اتخاذ أي قرار.',
            style: const TextStyle(
              fontSize: 11.5,
              color: AppColors.muted,
              height: 1.6,
            ),
          ),
        ],
      ),
    );
  }

  Widget _aboutCard(AppState app) {
    final meta = app.meta ?? const <String, dynamic>{};
    final news = (meta['news'] as Map?)?.cast<String, dynamic>();
    final newsAvailable = news?['available'] == true;
    final newsUnavailable = news is Map && !newsAvailable;
    final provider = news?['provider']?.toString() ?? '';
    final providerLabel = provider == 'google_news' ? 'Google News' : provider;
    final lastSync = timeAgo(news?['last_at']?.toString());
    final newsDetail = newsAvailable
        ? [
            if (lastSync.isNotEmpty) 'آخر مزامنة: $lastSync',
            '${news?['stored_total'] ?? 0} عنوان مخزّن',
            '${news?['stocks_covered'] ?? 0}/${news?['total_stocks'] ?? 0} سهم لديه أخبار',
            'التصنيف آلي بالكلمات المفتاحية',
          ].join(' · ')
        : null;
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const SectionHeader(
            title: 'حالة النظام',
            subtitle: 'مكونات التحليل المتاحة حاليًا.',
          ),
          InfoRow(
            label: 'التحليل الفني',
            value: 'متاح',
            valueColor: AppColors.green,
          ),
          InfoRow(
            label: 'التحليل الأساسي',
            value: app.demoMode
                ? 'متاح (بيانات محاكاة)'
                : meta['fundamentals_available'] == true
                ? 'متاح — بيانات فعلية (TradingView)'
                : 'غير متاح',
            valueColor: app.demoMode
                ? AppColors.amber
                : meta['fundamentals_available'] == true
                ? AppColors.green
                : AppColors.muted,
          ),
          InfoRow(
            label: 'مؤشرات السوق',
            value: meta['indices_available'] == true
                ? 'متاح — EGX30 و EGX70'
                : 'غير متاح',
            valueColor: meta['indices_available'] == true
                ? AppColors.green
                : AppColors.muted,
          ),
          InfoRow(
            label: 'تحليل الأخبار',
            value: newsAvailable
                ? 'متاح — $providerLabel (تصنيف آلي)'
                : 'غير متاح',
            valueColor: newsAvailable ? AppColors.green : AppColors.muted,
          ),
          if (newsDetail != null) ...[
            const SizedBox(height: 4),
            Text(
              newsDetail,
              style: const TextStyle(
                fontSize: 11.5,
                color: AppColors.muted,
                height: 1.55,
              ),
            ),
          ],
          if (newsUnavailable) ...[
            const SizedBox(height: 4),
            Text(
              (news?['reason_ar'] as String?) ?? 'لا يوجد مزوّد أخبار مُهيأ.',
              style: const TextStyle(
                fontSize: 11.5,
                color: AppColors.muted,
                height: 1.55,
              ),
            ),
          ],
          const Divider(height: 22),
          Text(
            (meta['disclaimer_ar'] as String?) ??
                'أداة بحث ومساعدة على القرار فقط. لا تنفذ أوامر تداول. الدرجات ليست احتمالات ربح.',
            style: const TextStyle(
              fontSize: 12,
              color: AppColors.muted,
              height: 1.6,
            ),
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  color: AppColors.surfaceAlt,
                  borderRadius: BorderRadius.circular(999),
                ),
                child: const Text(
                  'الإصدار 1.0.0',
                  style: TextStyle(fontSize: 11, color: AppColors.muted),
                ),
              ),
              const SizedBox(width: 8),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  color: AppColors.greenSoft,
                  borderRadius: BorderRadius.circular(999),
                ),
                child: const Text(
                  'EGX فقط',
                  style: TextStyle(fontSize: 11, color: AppColors.green),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
