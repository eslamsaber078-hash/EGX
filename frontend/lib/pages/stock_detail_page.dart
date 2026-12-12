import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:url_launcher/url_launcher.dart';

import '../core/api.dart';
import '../core/format.dart';
import '../core/smooth_scroll.dart';
import '../core/theme.dart';
import '../state/app_state.dart';
import '../widgets/common.dart';
import '../widgets/page_header.dart';
import '../widgets/price_chart.dart';
import '../widgets/signal_widgets.dart';
import '../widgets/trade_dialog.dart';

class StockDetailPage extends StatefulWidget {
  const StockDetailPage({super.key, required this.symbol});
  final String symbol;

  @override
  State<StockDetailPage> createState() => _StockDetailPageState();
}

class _StockDetailPageState extends State<StockDetailPage> {
  Map<String, dynamic>? _data;
  bool _loading = true;
  String? _error;
  bool _watchBusy = false;
  String _range = '3M';

  ApiClient get _api => context.read<AppState>().api;

  @override
  void initState() {
    super.initState();
    _fetch();
  }

  Future<void> _fetch() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final d = await _api.stock(widget.symbol);
      if (!mounted) return;
      setState(() {
        _data = d;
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

  Future<void> _toggleWatch() async {
    setState(() => _watchBusy = true);
    try {
      final added = await _api.toggleWatchlist(widget.symbol);
      if (!mounted) return;
      setState(() => _data?['in_watchlist'] = added);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            added
                ? 'تمت إضافة السهم إلى قائمة المراقبة.'
                : 'تمت إزالة السهم من قائمة المراقبة.',
          ),
        ),
      );
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('$e')));
      }
    } finally {
      if (mounted) setState(() => _watchBusy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) {
      return Scaffold(
        backgroundColor: AppColors.bg,
        body: SafeArea(
          child: Column(
            children: [
              const SizedBox(height: 8),
              _topBar(),
              const Expanded(child: LoadingView()),
            ],
          ),
        ),
      );
    }
    if (_error != null || _data == null) {
      return Scaffold(
        backgroundColor: AppColors.bg,
        body: SafeArea(
          child: Column(
            children: [
              const SizedBox(height: 8),
              _topBar(),
              Expanded(
                child: ErrorView(
                  message: _error ?? 'تعذر تحميل السهم',
                  onRetry: _fetch,
                ),
              ),
            ],
          ),
        ),
      );
    }

    final d = _data!;
    final quote = (d['quote'] as Map?)?.cast<String, dynamic>() ?? const {};
    final chart = (d['chart'] as Map?)?.cast<String, dynamic>() ?? const {};
    final tech = (d['technical'] as Map?)?.cast<String, dynamic>() ?? const {};
    final fund =
        (d['fundamental'] as Map?)?.cast<String, dynamic>() ?? const {};
    final news = (d['news'] as Map?)?.cast<String, dynamic>() ?? const {};
    final signal = (d['latest_signal'] as Map?)?.cast<String, dynamic>();
    final history =
        (d['signals'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final watched = d['in_watchlist'] == true;
    final verification =
        (d['verification'] as Map?)?.cast<String, dynamic>() ?? const {};

    final allDates = ((chart['dates'] as List?) ?? const [])
        .map((e) => e.toString())
        .toList();
    final allClose = ((chart['close'] as List?) ?? const [])
        .map((e) => (e as num).toDouble())
        .toList();
    final rangeCount = const {'1M': 22, '3M': 66, '6M': 130, '1Y': 260};
    final take = rangeCount[_range] ?? 66;
    final start = (allClose.length - take).clamp(0, allClose.length);
    final dates = allDates.sublist(start);
    final closes = allClose.sublist(start);
    final lineColor = closes.length > 1 && closes.last >= closes.first
        ? AppColors.green
        : AppColors.red;

    return Scaffold(
      backgroundColor: AppColors.bg,
      body: SafeArea(
        child: SmoothScrollView(
          storageKey: 'stock_${widget.symbol}',
          padding: const EdgeInsets.fromLTRB(20, 12, 20, 40),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 1280),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _topBar(),
                  const SizedBox(height: 8),
                  const DemoBanner(compact: true),
                  const SizedBox(height: 16),
                  AppCard(
                    child: LayoutBuilder(
                      builder: (context, c) {
                        return Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Wrap(
                                    crossAxisAlignment:
                                        WrapCrossAlignment.center,
                                    spacing: 10,
                                    runSpacing: 6,
                                    children: [
                                      Text(
                                        d['symbol'] ?? '',
                                        style: const TextStyle(
                                          fontSize: 30,
                                          fontWeight: FontWeight.w700,
                                        ),
                                      ),
                                      Text(
                                        d['name_ar'] ?? '',
                                        style: const TextStyle(
                                          fontSize: 17,
                                          color: AppColors.muted,
                                        ),
                                      ),
                                      Container(
                                        padding: const EdgeInsets.symmetric(
                                          horizontal: 8,
                                          vertical: 3,
                                        ),
                                        decoration: BoxDecoration(
                                          color: AppColors.surfaceAlt,
                                          borderRadius: BorderRadius.circular(
                                            99,
                                          ),
                                        ),
                                        child: Text(
                                          d['sector_ar'] ?? '',
                                          style: const TextStyle(
                                            fontSize: 11,
                                            color: AppColors.muted,
                                          ),
                                        ),
                                      ),
                                    ],
                                  ),
                                  const SizedBox(height: 10),
                                  Wrap(
                                    crossAxisAlignment:
                                        WrapCrossAlignment.center,
                                    spacing: 12,
                                    children: [
                                      Text(
                                        '${money((quote['close'] as num?)?.toDouble())} ج.م',
                                        style: const TextStyle(
                                          fontSize: 24,
                                          fontWeight: FontWeight.w700,
                                        ),
                                      ),
                                      ChangeText(
                                        value: quote['change_pct'] as num?,
                                        fontSize: 15,
                                      ),
                                      if (signal != null)
                                        ActionChipView(
                                          action: signal['action'] as String?,
                                        ),
                                    ],
                                  ),
                                  const SizedBox(height: 8),
                                  Text(
                                    'آخر جلسة: ${(quote['date'] ?? '—')} · ${d['bars'] ?? 0} جلسة تاريخية متاحة',
                                    style: const TextStyle(
                                      fontSize: 11.5,
                                      color: AppColors.muted,
                                    ),
                                  ),
                                  if (verification['available'] == true &&
                                      verification['ok'] != null) ...[
                                    const SizedBox(height: 7),
                                    _VerificationLine(
                                      verified: verification['ok'] == true,
                                      deviationPct:
                                          (verification['deviation_pct']
                                                  as num?)
                                              ?.toDouble(),
                                    ),
                                  ],
                                ],
                              ),
                            ),
                            Column(
                              children: [
                                IconButton(
                                  onPressed: _watchBusy ? null : _toggleWatch,
                                  icon: _watchBusy
                                      ? const SizedBox(
                                          width: 20,
                                          height: 20,
                                          child: CircularProgressIndicator(
                                            strokeWidth: 2,
                                          ),
                                        )
                                      : Icon(
                                          watched
                                              ? Icons.star
                                              : Icons.star_border,
                                          color: AppColors.amber,
                                        ),
                                  tooltip: watched
                                      ? 'إزالة من المراقبة'
                                      : 'إضافة للمراقبة',
                                  style: IconButton.styleFrom(
                                    backgroundColor: AppColors.surfaceAlt,
                                    side: const BorderSide(
                                      color: AppColors.border,
                                    ),
                                    shape: RoundedRectangleBorder(
                                      borderRadius: BorderRadius.circular(12),
                                    ),
                                  ),
                                ),
                                const SizedBox(height: 8),
                                IconButton(
                                  onPressed: () async {
                                    await showTradeDialog(
                                      context,
                                      _api,
                                      symbol: widget.symbol,
                                      price: (quote['close'] as num?)
                                          ?.toDouble(),
                                      side: signal?['action'] == 'SELL'
                                          ? 'SELL'
                                          : 'BUY',
                                    );
                                  },
                                  icon: const Icon(
                                    Icons.swap_horiz,
                                    color: AppColors.green,
                                  ),
                                  tooltip: 'تداول افتراضي',
                                  style: IconButton.styleFrom(
                                    backgroundColor: AppColors.greenSoft,
                                    side: BorderSide(
                                      color: AppColors.green.withValues(
                                        alpha: 0.4,
                                      ),
                                    ),
                                    shape: RoundedRectangleBorder(
                                      borderRadius: BorderRadius.circular(12),
                                    ),
                                  ),
                                ),
                              ],
                            ),
                          ],
                        );
                      },
                    ),
                  ),
                  const SizedBox(height: 14),
                  LayoutBuilder(
                    builder: (context, c) {
                      final wide = c.maxWidth > 940;
                      final chartCard = AppCard(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            Row(
                              children: [
                                const Text(
                                  'حركة السعر',
                                  style: TextStyle(
                                    fontSize: 16,
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                                const Spacer(),
                                RangeChips(
                                  ranges: const ['1M', '3M', '6M', '1Y'],
                                  selected: _range,
                                  onSelect: (r) => setState(() => _range = r),
                                ),
                              ],
                            ),
                            const SizedBox(height: 16),
                            PriceLineChart(
                              dates: dates,
                              values: closes,
                              color: lineColor,
                              height: 280,
                            ),
                          ],
                        ),
                      );
                      final plans = Column(
                        children: [
                          if (signal != null)
                            TradePlanCard(signal: signal, compact: true),
                          const SizedBox(height: 12),
                          if (signal != null) ReasonsCard(signal: signal),
                        ],
                      );
                      if (wide) {
                        return Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Expanded(flex: 3, child: chartCard),
                            const SizedBox(width: 14),
                            Expanded(flex: 2, child: plans),
                          ],
                        );
                      }
                      return Column(
                        children: [
                          chartCard,
                          const SizedBox(height: 14),
                          plans,
                        ],
                      );
                    },
                  ),
                  const SizedBox(height: 14),
                  _TechnicalCard(tech: tech),
                  const SizedBox(height: 14),
                  _FundamentalCard(fund: fund),
                  const SizedBox(height: 14),
                  _NewsCard(news: news),
                  const SizedBox(height: 14),
                  AppCard(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const SectionHeader(
                          title: 'سجل الإشارات',
                          subtitle: 'أحدث التحليلات المسجلة لهذا السهم',
                        ),
                        if (history.isEmpty)
                          const EmptyState(
                            icon: Icons.history,
                            title: 'لا يوجد سجل إشارات بعد',
                          )
                        else
                          for (final h in history.take(10))
                            Padding(
                              padding: const EdgeInsets.only(bottom: 8),
                              child: SignalTile(
                                item: h,
                                dense: true,
                                onTap: null,
                              ),
                            ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 18),
                  const Text(
                    'هذا التحليل أداة مساعدة على القرار وليس توصية استثمارية. الدرجات ليست احتمالات ربح، والأداء التاريخي لا يضمن النتائج المستقبلية. نفّذ قراراتك بنفسك من تطبيق الوسيط.',
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      fontSize: 11.5,
                      color: AppColors.muted,
                      height: 1.6,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _topBar() {
    return Row(
      children: [
        IconButton(
          onPressed: () => Navigator.pop(context),
          icon: const Icon(Icons.arrow_forward, color: AppColors.text),
          tooltip: 'رجوع',
        ),
        Text(
          widget.symbol,
          style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
        ),
        const Spacer(),
      ],
    );
  }
}

class _VerificationLine extends StatelessWidget {
  const _VerificationLine({required this.verified, this.deviationPct});
  final bool verified;
  final double? deviationPct;

  @override
  Widget build(BuildContext context) {
    final color = verified ? AppColors.green : AppColors.amber;
    final text = verified
        ? 'سعر الإغلاق موثق ومطابق للمصدر الثاني (TradingView)'
        : 'لم يتطابق سعر الإغلاق مع المصدر الثاني${deviationPct == null ? '' : ' (فرق ${deviationPct!.toStringAsFixed(1)}%)'} — تم تعليق الإشارة';
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Icon(
          verified ? Icons.verified_outlined : Icons.warning_amber_rounded,
          size: 15,
          color: color,
        ),
        const SizedBox(width: 6),
        Expanded(
          child: Text(
            text,
            style: TextStyle(fontSize: 11.5, color: color, height: 1.4),
          ),
        ),
      ],
    );
  }
}

class _TechnicalCard extends StatelessWidget {
  const _TechnicalCard({required this.tech});
  final Map<String, dynamic> tech;

  @override
  Widget build(BuildContext context) {
    final ind =
        (tech['indicators'] as Map?)?.cast<String, dynamic>() ?? const {};
    final dq = (ind['data_quality'] as Map?)?.cast<String, dynamic>();
    final components =
        (tech['components'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final score = (tech['score'] as num?)?.toDouble();

    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Expanded(
                child: SectionHeader(
                  title: 'التحليل الفني',
                  subtitle:
                      'مؤشرات محسوبة على بيانات يومية فقط دون استخدام بيانات مستقبلية',
                ),
              ),
              if (score != null) ...[
                const SizedBox(width: 12),
                ScoreRing(
                  score: score,
                  action: score >= 50 ? 'BUY' : 'SELL',
                  size: 64,
                ),
              ],
            ],
          ),
          Wrap(
            spacing: 10,
            runSpacing: 10,
            children: [
              _kv('الاتجاه', trendLabel(tech['trend'] as String?)),
              _kv('RSI (14)', _num(ind['rsi14'], 1)),
              _kv('MACD', _num(ind['macd_hist'], 2)),
              _kv('EMA 20', money((ind['ema20'] as num?)?.toDouble())),
              _kv('EMA 50', money((ind['ema50'] as num?)?.toDouble())),
              _kv('EMA 200', money((ind['ema200'] as num?)?.toDouble())),
              _kv('ATR %', _num(ind['atr_pct'], 2, suffix: '%')),
              _kv('الحجم/المتوسط', _num(ind['volume_ratio'], 2, suffix: '×')),
              _kv('الدعم', money((ind['support'] as num?)?.toDouble())),
              _kv('المقاومة', money((ind['resistance'] as num?)?.toDouble())),
            ],
          ),
          if (dq != null) ...[
            const SizedBox(height: 10),
            _qualityLine(dq),
          ],
          const SizedBox(height: 14),
          for (final c in components)
            Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          c['label_ar'] ?? '',
                          style: const TextStyle(
                            fontWeight: FontWeight.w700,
                            fontSize: 13,
                          ),
                        ),
                      ),
                      Text(
                        ((c['delta'] as num?) ?? 0) > 0
                            ? '+${_num(c['delta'], 1)}'
                            : _num(c['delta'], 1),
                        textDirection: TextDirection.ltr,
                        style: TextStyle(
                          fontWeight: FontWeight.w700,
                          fontSize: 12.5,
                          color: ((c['delta'] as num?) ?? 0) > 0
                              ? AppColors.green
                              : ((c['delta'] as num?) ?? 0) < 0
                              ? AppColors.red
                              : AppColors.muted,
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(
                    c['explanation_ar'] ?? '',
                    style: const TextStyle(
                      fontSize: 12,
                      color: AppColors.muted,
                      height: 1.5,
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }

  Widget _qualityLine(Map<String, dynamic> dq) {
    final suspect = (dq['suspect_bars'] as num?)?.toInt() ?? 0;
    final jumps = (dq['suspect_close_jumps'] as num?)?.toInt() ?? 0;
    final recent = (dq['suspect_close_jumps_recent60'] as num?)?.toInt() ?? 0;
    final last = dq['last_suspect_close_jump_date']?.toString();
    final jumpText = jumps > 0
        ? '$jumps قفزة إغلاق مشتبهة'
              ' (منها $recent خلال آخر 60 جلسة'
              '${last != null ? '، آخرها $last' : ''})'
        : 'لا توجد قفزات إغلاق مشتبهة';

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: AppColors.surfaceAlt,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            'جودة البيانات: $suspect شمعة مشتبهة · $jumpText',
            style: const TextStyle(fontSize: 11.5, color: AppColors.muted),
          ),
          const SizedBox(height: 3),
          const Text(
            'القفزة المشتبهة هي شمعة مشتبهة تحرّك إغلاقها أكثر من 10% مقابل الجلسة السابقة؛ '
            'تُعرض للشفافية فقط ولا تغيّر أي مؤشر أو إشارة.',
            style: TextStyle(fontSize: 10.5, color: AppColors.muted, height: 1.4),
          ),
        ],
      ),
    );
  }

  Widget _kv(String label, String value) {
    return Container(
      width: 132,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: AppColors.surfaceAlt,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            label,
            style: const TextStyle(fontSize: 10.5, color: AppColors.muted),
          ),
          const SizedBox(height: 3),
          Text(
            value,
            style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
          ),
        ],
      ),
    );
  }

  static String _num(dynamic v, int digits, {String suffix = ''}) {
    if (v == null) return '—';
    final n = (v as num).toDouble();
    return '${n.toStringAsFixed(digits)}$suffix';
  }
}

class _FundamentalCard extends StatelessWidget {
  const _FundamentalCard({required this.fund});
  final Map<String, dynamic> fund;

  @override
  Widget build(BuildContext context) {
    final metrics =
        (fund['metrics'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final score = (fund['score'] as num?)?.toDouble();
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Expanded(
                child: SectionHeader(
                  title: 'التحليل المالي الأساسي',
                  subtitle: 'تُستبعد المؤشرات غير المتاحة من التقييم',
                ),
              ),
              if (score != null)
                ScoreRing(
                  score: score,
                  action: score >= 50 ? 'BUY' : 'SELL',
                  size: 64,
                ),
            ],
          ),
          if (!(fund['available'] == true))
            const EmptyState(
              icon: Icons.account_balance,
              title: 'لا توجد بيانات مالية متاحة',
              subtitle: 'لم يتم استخدام أي أرقام مفترضة.',
            )
          else ...[
            Wrap(
              spacing: 8,
              children: [
                fund['is_demo'] == true
                    ? const Chip(
                        label: Text(
                          'بيانات تجريبية',
                          style: TextStyle(
                            fontSize: 11,
                            color: AppColors.amber,
                          ),
                        ),
                        backgroundColor: AppColors.amberSoft,
                        side: BorderSide.none,
                      )
                    : Chip(
                        label: Text(
                          'بيانات فعلية · ${fund['source'] ?? ''}'.trim(),
                          style: const TextStyle(
                            fontSize: 11,
                            color: AppColors.green,
                          ),
                        ),
                        backgroundColor: AppColors.greenSoft,
                        side: BorderSide.none,
                      ),
              ],
            ),
            const SizedBox(height: 8),
            for (final m in metrics)
              if (m['available'] == true)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 5),
                  child: Row(
                    children: [
                      Expanded(
                        child: Text(
                          m['label_ar'] ?? '',
                          style: const TextStyle(
                            fontSize: 12.5,
                            color: AppColors.muted,
                          ),
                        ),
                      ),
                      Text(
                        '${m['value']}${m['unit'] == '%'
                            ? '%'
                            : m['unit'] == '×'
                            ? '×'
                            : ' ج.م'}',
                        style: const TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      const SizedBox(width: 10),
                      SizedBox(
                        width: 130,
                        child: Text(
                          m['assessment_ar'] ?? '',
                          textAlign: TextAlign.left,
                          style: const TextStyle(
                            fontSize: 11,
                            color: AppColors.muted,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
            const SizedBox(height: 8),
            Text(
              'الفترة: ${fund['period'] ?? '—'} · المصدر: ${fund['source'] ?? '—'}',
              style: const TextStyle(fontSize: 10.5, color: AppColors.muted),
            ),
            if ((fund['note_ar'] ?? '').toString().isNotEmpty) ...[
              const SizedBox(height: 4),
              Text(
                fund['note_ar'].toString(),
                style: const TextStyle(fontSize: 10.5, color: AppColors.amber),
              ),
            ],
          ],
        ],
      ),
    );
  }
}

class _NewsCard extends StatelessWidget {
  const _NewsCard({required this.news});
  final Map<String, dynamic> news;

  @override
  Widget build(BuildContext context) {
    final available = news['available'] == true;
    final items = (news['items'] as List?) ?? const [];
    final score = (news['score'] as num?)?.toDouble();
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SectionHeader(
            title: 'الأخبار والتحليل الإخباري',
            subtitle: available
                ? 'عناوين حقيقية مع المصدر وتاريخ النشر · التصنيف آلي بالكلمات المفتاحية'
                : 'تصنيف إيجابي/سلبي وأثره المتوقع عند توفر مزوّد أخبار',
          ),
          if (available && score != null) ...[
            Text(
              'درجة الأخبار: ${score.round()}/100 خلال آخر 30 يومًا',
              style: const TextStyle(fontSize: 12, color: AppColors.muted),
            ),
            const SizedBox(height: 6),
          ],
          if (!available || items.isEmpty)
            Container(
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(
                color: AppColors.surfaceAlt,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: AppColors.border),
              ),
              child: Row(
                children: [
                  const Icon(Icons.newspaper_outlined, color: AppColors.muted),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      (news['reason_ar'] ??
                              'تحليل الأخبار غير متاح حاليًا. لا يتم إنشاء أخبار وهمية.')
                          .toString(),
                      style: const TextStyle(
                        fontSize: 12.5,
                        color: AppColors.muted,
                        height: 1.5,
                      ),
                    ),
                  ),
                ],
              ),
            )
          else ...[
            for (final (i, item) in items.cast<Map>().indexed) ...[
              if (i > 0) const Divider(height: 1),
              _NewsTile(item: item),
            ],
            if (news['note_ar'] != null) ...[
              const SizedBox(height: 8),
              Text(
                news['note_ar'].toString(),
                style: const TextStyle(
                  fontSize: 11,
                  color: AppColors.muted,
                  height: 1.5,
                ),
              ),
            ],
          ],
        ],
      ),
    );
  }
}

class _NewsTile extends StatelessWidget {
  const _NewsTile({required this.item});
  final Map item;

  static String _sentimentAr(Object? value) => switch (value) {
    'positive' => 'إيجابي',
    'negative' => 'سلبي',
    _ => 'محايد',
  };

  static String _impactAr(Object? value) => switch (value) {
    'high' => 'عالي',
    'medium' => 'متوسط',
    _ => 'منخفض',
  };

  @override
  Widget build(BuildContext context) {
    final sentiment = item['sentiment'];
    final color = sentiment == 'positive'
        ? AppColors.green
        : sentiment == 'negative'
        ? AppColors.red
        : AppColors.muted;
    final url = item['url']?.toString() ?? '';
    final meta =
        '${item['source'] ?? ''} · ${timeAgo(item['published_at']?.toString())} · تأثير ${_impactAr(item['impact'])}';
    return InkWell(
      onTap: url.isEmpty
          ? null
          : () =>
                launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(
                  child: Text(
                    item['title']?.toString() ?? '',
                    style: const TextStyle(fontSize: 13, height: 1.5),
                  ),
                ),
                const SizedBox(width: 8),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 3,
                  ),
                  decoration: BoxDecoration(
                    color: color.withValues(alpha: 0.14),
                    borderRadius: BorderRadius.circular(99),
                    border: Border.all(color: color.withValues(alpha: 0.4)),
                  ),
                  child: Text(
                    _sentimentAr(sentiment),
                    style: TextStyle(
                      fontSize: 10.5,
                      color: color,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 5),
            Row(
              children: [
                Expanded(
                  child: Text(
                    meta,
                    style: const TextStyle(
                      fontSize: 11,
                      color: AppColors.muted,
                    ),
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                if (url.isNotEmpty)
                  const Icon(
                    Icons.open_in_new,
                    size: 13,
                    color: AppColors.muted,
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
