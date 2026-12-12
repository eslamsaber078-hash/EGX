import 'dart:async';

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
import '../widgets/trade_dialog.dart';
import 'stock_detail_page.dart';

class AdvisorPage extends StatefulWidget {
  const AdvisorPage({super.key});

  @override
  State<AdvisorPage> createState() => _AdvisorPageState();
}

class _AdvisorPageState extends State<AdvisorPage> {
  Map<String, dynamic>? _data;
  bool _loading = true;
  bool _fetching = false;
  String? _error;
  Timer? _timer;
  final TextEditingController _capital = TextEditingController(text: '100000');
  double _riskPct = 1.0;
  DateTime? _lastFetch;

  ApiClient get _api => context.read<AppState>().api;

  @override
  void initState() {
    super.initState();
    _fetch();
    _timer = Timer.periodic(const Duration(seconds: 60), (_) => _fetch(silent: true));
  }

  @override
  void dispose() {
    _timer?.cancel();
    _capital.dispose();
    super.dispose();
  }

  double get _capitalValue =>
      double.tryParse(_capital.text.replaceAll(',', '').trim()) ?? 100000;

  Future<void> _fetch({bool silent = false}) async {
    if (_fetching) return;
    setState(() {
      _fetching = true;
      if (!silent && _data == null) _loading = true;
    });
    try {
      final d = await _api.advisor(capital: _capitalValue, riskPct: _riskPct);
      if (!mounted) return;
      setState(() {
        _data = d;
        _error = null;
        _loading = false;
        _lastFetch = DateTime.now();
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.toString();
        _loading = false;
      });
    } finally {
      if (mounted) setState(() => _fetching = false);
    }
  }

  Future<void> _openStock(String symbol) async {
    await Navigator.of(context).push(
      MaterialPageRoute(builder: (_) => StockDetailPage(symbol: symbol)),
    );
  }

  Future<void> _paperTrade(Map<String, dynamic> c) async {
    final isBuy = c['action'] == 'BUY';
    final plans = _map(c['plans']);
    final holding = c['holding'] is Map ? _map(c['holding']) : const <String, dynamic>{};
    final state = context.read<AppState>();
    final done = await showTradeDialog(
      context,
      _api,
      symbol: c['symbol'] as String?,
      price: _num(c['price']),
      quantity: isBuy ? _num(plans['shares']) : _num(holding['quantity']),
      side: isBuy ? 'BUY' : 'SELL',
    );
    if (done == true && mounted) {
      await _fetch(silent: true);
      await state.reload();
    }
  }

  @override
  Widget build(BuildContext context) {
    return SmoothScrollView(
      storageKey: 'advisor',
      padding: const EdgeInsets.fromLTRB(20, 24, 20, 40),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 1280),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              PageHeader(
                title: 'المرشد',
                subtitle:
                    'أفضل صفقة الآن مع أسبابها ومصادرها — يُعاد الحساب تلقائيًا كل دقيقة دون تدخل منك',
                actions: [
                  _AutoBadge(last: _lastFetch, fetching: _fetching),
                  NavIconButton(
                    icon: Icons.refresh,
                    tooltip: 'تحديث التوصية الآن',
                    onPressed: _fetching ? null : () => _fetch(),
                  ),
                ],
              ),
              if (_loading)
                const Padding(
                  padding: EdgeInsets.only(top: 40),
                  child: LoadingView(label: 'جارٍ ترتيب إشارات اليوم...'),
                )
              else if (_error != null && _data == null)
                ErrorView(message: _error!, onRetry: _fetch)
              else if (_data != null)
                ..._content(_data!),
            ],
          ),
        ),
      ),
    );
  }

  List<Widget> _content(Map<String, dynamic> d) {
    final bestBuy = d['best_buy'] is Map ? _map(d['best_buy']) : null;
    final bestSell = d['best_sell'] is Map ? _map(d['best_sell']) : null;
    final alternatives = _list(d['alternatives']).map(_map).toList();
    final positions = _list(d['positions_advice']).map(_map).toList();

    return [
      _MarketStrip(data: d),
      const SizedBox(height: 14),
      _Controls(
        capital: _capital,
        riskPct: _riskPct,
        busy: _fetching,
        onRiskChanged: (v) {
          setState(() => _riskPct = v);
          _fetch();
        },
        onApply: _fetch,
      ),
      const SizedBox(height: 18),
      if (bestBuy != null) ...[
        SectionHeader(
          title: 'أفضل فرصة شراء',
          subtitle: 'مرتبة حسب الدرجة بعد استبعاد غير الموثّق وغير الحديث',
        ),
        _TradeCard(
          candidate: bestBuy,
          isBuy: true,
          onAnalyze: () => _openStock(bestBuy['symbol'] as String),
          onTrade: () => _paperTrade(bestBuy),
        ),
      ] else
        AppCard(
          color: AppColors.amberSoft,
          child: Row(
            children: [
              const Icon(Icons.hourglass_empty, color: AppColors.amber),
              const SizedBox(width: 12),
              Expanded(
                child: Text(
                  (d['hold_note_ar'] ?? 'لا توجد فرصة شراء موثقة الآن.').toString(),
                  style: const TextStyle(color: AppColors.amber, height: 1.6),
                ),
              ),
            ],
          ),
        ),
      if (bestSell != null) ...[
        const SizedBox(height: 24),
        SectionHeader(
          title: 'أقوى إشارة بيع / تخفيف',
          subtitle: 'لمن يملك السهم — تعني تقليل التعرض أو الخروج وليس بيعًا مكشوفًا',
        ),
        _TradeCard(
          candidate: bestSell,
          isBuy: false,
          onAnalyze: () => _openStock(bestSell['symbol'] as String),
          onTrade: bestSell['holding'] is Map ? () => _paperTrade(bestSell) : null,
        ),
      ],
      if (alternatives.isNotEmpty) ...[
        const SizedBox(height: 24),
        SectionHeader(
          title: 'بدائل تستحق المتابعة',
          subtitle: 'نفس الشروط بدرجات أقل من الصفقة الأولى',
        ),
        for (final alt in alternatives)
          Padding(
            padding: const EdgeInsets.only(bottom: 10),
            child: _AlternativeRow(
              candidate: alt,
              onTap: () => _openStock(alt['symbol'] as String),
            ),
          ),
      ],
      const SizedBox(height: 18),
      SectionHeader(
        title: 'محفظتك التجريبية',
        subtitle: positions.isEmpty
            ? 'لا توجد مراكز مفتوحة — جرّب الصفقة أعلاه افتراضيًا'
            : 'توصية لكل مركز مفتوح حسب إشارته وخطته',
      ),
      if (positions.isEmpty)
        const AppCard(
          child: EmptyState(
            icon: Icons.work_outline,
            title: 'لا توجد مراكز مفتوحة',
            subtitle: 'استخدم زر الشراء الافتراضي في بطاقة الصفقة لتجربة القرار.',
          ),
        )
      else
        for (final p in positions)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: _PositionRow(
              advice: p,
              onTap: () => _openStock(p['symbol'] as String),
            ),
          ),
      const SizedBox(height: 18),
      _MethodCard(
        methodology: (d['methodology_ar'] ?? '').toString(),
        disclaimer: (d['disclaimer_ar'] ?? '').toString(),
        dataStatus: _map(d['data_status']),
      ),
      if (_error != null) ...[
        const SizedBox(height: 10),
        Text(
          'تعذّر التحديث التلقائي الأخير: $_error',
          textAlign: TextAlign.center,
          style: const TextStyle(color: AppColors.red, fontSize: 11.5),
        ),
      ],
    ];
  }
}

class _AutoBadge extends StatelessWidget {
  const _AutoBadge({required this.last, required this.fetching});
  final DateTime? last;
  final bool fetching;

  String get _clock {
    if (last == null) return '—';
    final h = last!.hour.toString().padLeft(2, '0');
    final m = last!.minute.toString().padLeft(2, '0');
    return '$h:$m';
  }

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(99),
        border: Border.all(color: AppColors.border),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          SizedBox(
            width: 9,
            height: 9,
            child: fetching
                ? const CircularProgressIndicator(strokeWidth: 1.6, color: AppColors.green)
                : Container(
                    decoration: const BoxDecoration(
                      color: AppColors.green,
                      shape: BoxShape.circle,
                    ),
                  ),
          ),
          const SizedBox(width: 7),
          Text(
            'تحديث تلقائي كل دقيقة · آخر حساب $_clock',
            style: const TextStyle(color: AppColors.muted, fontSize: 11.5),
          ),
        ],
      ),
    );
  }
}

class _MarketStrip extends StatelessWidget {
  const _MarketStrip({required this.data});
  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final market = _map(data['market']);
    final counts = _map(market['counts']);
    final status = _map(data['data_status']);
    final verification = _map(status['verification']);
    final news = _map(status['news']);
    final chips = <Widget>[
      _chip(Icons.schedule, 'البيانات حتى ${status['data_end_date'] ?? '—'}'),
      _chip(
        Icons.verified_outlined,
        'تحقق مستقل ${verification['verified'] ?? '—'}/${verification['total'] ?? '—'}',
      ),
      _chip(
        Icons.newspaper,
        'أخبار ${news['stocks_covered'] ?? '—'}/${news['total_stocks'] ?? '—'} سهم',
      ),
      _chip(
        Icons.trending_up,
        '${market['direction_ar'] ?? ''} · صاعد ${market['advancers'] ?? '—'} / هابط ${market['decliners'] ?? '—'}',
      ),
      _chip(
        Icons.filter_alt_outlined,
        'شراء ${counts['buy'] ?? '—'} · بيع ${counts['sell'] ?? '—'} · انتظار ${counts['hold'] ?? '—'}',
      ),
    ];
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      children: chips,
    );
  }

  Widget _chip(IconData icon, String text) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(99),
        border: Border.all(color: AppColors.border),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 14, color: AppColors.muted),
          const SizedBox(width: 6),
          Text(text, style: const TextStyle(color: AppColors.muted, fontSize: 11.5)),
        ],
      ),
    );
  }
}

class _Controls extends StatelessWidget {
  const _Controls({
    required this.capital,
    required this.riskPct,
    required this.busy,
    required this.onRiskChanged,
    required this.onApply,
  });
  final TextEditingController capital;
  final double riskPct;
  final bool busy;
  final ValueChanged<double> onRiskChanged;
  final VoidCallback onApply;

  @override
  Widget build(BuildContext context) {
    return AppCard(
      padding: const EdgeInsets.all(14),
      child: Wrap(
        spacing: 12,
        runSpacing: 10,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          SizedBox(
            width: 190,
            child: TextField(
              controller: capital,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: const InputDecoration(
                labelText: 'رأس المال (ج.م)',
                isDense: true,
              ),
            ),
          ),
          SizedBox(
            width: 170,
            child: DropdownButtonFormField<double>(
              initialValue: riskPct,
              decoration: const InputDecoration(labelText: 'مخاطرة الصفقة', isDense: true),
              items: const [
                DropdownMenuItem(value: 0.5, child: Text('0.5%')),
                DropdownMenuItem(value: 1.0, child: Text('1%')),
                DropdownMenuItem(value: 2.0, child: Text('2%')),
                DropdownMenuItem(value: 3.0, child: Text('3%')),
              ],
              onChanged: busy ? null : (v) => onRiskChanged(v ?? 1.0),
            ),
          ),
          FilledButton.icon(
            onPressed: busy ? null : onApply,
            icon: const Icon(Icons.calculate_outlined, size: 18),
            label: const Text('احسب التوصية'),
          ),
          const Text(
            'حجم المركز = ميزانية المخاطرة ÷ المسافة للوقف، بحد أقصى 20% من رأس المال في سهم واحد.',
            style: TextStyle(color: AppColors.muted, fontSize: 10.5),
          ),
        ],
      ),
    );
  }
}

class _TradeCard extends StatelessWidget {
  const _TradeCard({
    required this.candidate,
    required this.isBuy,
    required this.onAnalyze,
    this.onTrade,
  });
  final Map<String, dynamic> candidate;
  final bool isBuy;
  final VoidCallback onAnalyze;
  final VoidCallback? onTrade;

  @override
  Widget build(BuildContext context) {
    final action = candidate['action'] as String? ?? (isBuy ? 'BUY' : 'SELL');
    final score = _num(candidate['total_score']) ?? 0;
    final price = _num(candidate['price']);
    final plans = _map(candidate['plans']);
    final holding = candidate['holding'] is Map ? _map(candidate['holding']) : null;
    final why = _strings(candidate['why_ar']);
    final reasons = _strings(candidate['reasons']);
    final risks = _strings(candidate['risks']);
    final sources = _list(candidate['sources']).map(_map).toList();
    final orderText = (candidate['order_ar'] ?? '').toString();
    final verified = candidate['verified'];

    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              ScoreRing(score: score, action: action, size: 88),
              const SizedBox(width: 16),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Flexible(
                          child: Text(
                            '${candidate['name_ar'] ?? ''}',
                            style: const TextStyle(fontSize: 21, fontWeight: FontWeight.w700),
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                        const SizedBox(width: 8),
                        Text(
                          '${candidate['symbol'] ?? ''}',
                          style: const TextStyle(
                            fontSize: 13,
                            color: AppColors.muted,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 4),
                    Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        Text(
                          (candidate['sector_ar'] ?? '').toString(),
                          style: const TextStyle(fontSize: 12, color: AppColors.muted),
                        ),
                        ActionChipView(action: action, compact: true),
                        _VerifiedChip(verified: verified),
                        if (candidate['trend'] != null)
                          Text(
                            'اتجاه ${_trendAr(candidate['trend'])}',
                            style: const TextStyle(fontSize: 11.5, color: AppColors.muted),
                          ),
                      ],
                    ),
                  ],
                ),
              ),
              Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(
                    '${money(price)} ج.م',
                    style: const TextStyle(fontSize: 21, fontWeight: FontWeight.w700),
                  ),
                  ChangeText(value: _num(candidate['change_pct']), fontSize: 12.5),
                  if (candidate['last_bar_date'] != null)
                    Text(
                      'إغلاق ${candidate['last_bar_date']}',
                      style: const TextStyle(fontSize: 10.5, color: AppColors.muted),
                    ),
                ],
              ),
            ],
          ),
          if (holding != null) ...[
            const SizedBox(height: 12),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
              decoration: BoxDecoration(
                color: AppColors.surfaceAlt,
                borderRadius: BorderRadius.circular(10),
              ),
              child: Text(
                'لديك ${_qty(holding['quantity'])} سهم بمتوسط ${money(_num(holding['avg_price']))} ج.م · '
                'القيمة الحالية ${money(_num(holding['market_value']))} ج.م · '
                'ربح/خسارة ${_signedMoney(_num(holding['unrealized_pnl']))} (${pct(_num(holding['pnl_pct']))})',
                style: const TextStyle(fontSize: 12.5, height: 1.5),
              ),
            ),
          ],
          const Divider(height: 26),
          const Text('لماذا هذه الصفقة؟', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700)),
          const SizedBox(height: 8),
          for (final line in why)
            Padding(
              padding: const EdgeInsets.only(bottom: 5),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Icon(Icons.arrow_left, size: 16, color: AppColors.blue),
                  const SizedBox(width: 4),
                  Expanded(
                    child: Text(line, style: const TextStyle(fontSize: 12.5, height: 1.6)),
                  ),
                ],
              ),
            ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 10,
            runSpacing: 10,
            children: [
              _PlanTile(label: 'منطقة الدخول', value: _zone(candidate)),
              _PlanTile(label: 'وقف الخسارة', value: _pn(candidate['stop_loss']), color: AppColors.red),
              _PlanTile(label: 'الهدف الأول', value: _pn(candidate['target1']), color: AppColors.green),
              _PlanTile(label: 'الهدف الثاني', value: _pn(candidate['target2']), color: AppColors.green),
              _PlanTile(label: 'العائد/المخاطرة', value: _rr(candidate['risk_reward'])),
              if (plans['shares'] != null)
                _PlanTile(
                  label: 'الحجم المقترح',
                  value: '${_qty(plans['shares'])} سهم',
                  sub: '≈ ${money(_num(plans['cost_egp']))} ج.م (${_num(plans['weight_pct'])}%)',
                ),
              if (plans['shares'] != null && (_num(plans['shares']) ?? 0) > 0)
                _PlanTile(
                  label: 'أقصى خسارة متوقعة',
                  value: '≈ ${money(_num(plans['max_loss_egp']))} ج.م',
                  color: AppColors.amber,
                  sub: 'عند تفعيل وقف الخسارة',
                ),
            ],
          ),
          if (orderText.isNotEmpty) ...[
            const SizedBox(height: 12),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: isBuy ? AppColors.greenSoft : AppColors.redSoft,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(
                  color: (isBuy ? AppColors.green : AppColors.red).withValues(alpha: 0.35),
                ),
              ),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Icon(
                    isBuy ? Icons.shopping_cart_outlined : Icons.output_outlined,
                    size: 18,
                    color: isBuy ? AppColors.green : AppColors.red,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      orderText,
                      style: TextStyle(
                        fontSize: 12.5,
                        height: 1.6,
                        color: isBuy ? AppColors.green : AppColors.red,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ],
          if (reasons.isNotEmpty) ...[
            const SizedBox(height: 16),
            const Text('الأسباب', style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700)),
            const SizedBox(height: 6),
            for (final r in reasons)
              Padding(
                padding: const EdgeInsets.only(bottom: 4),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Icon(Icons.check_circle_outline, size: 15, color: AppColors.green),
                    const SizedBox(width: 7),
                    Expanded(
                      child: Text(r, style: const TextStyle(fontSize: 12.5, height: 1.6)),
                    ),
                  ],
                ),
              ),
          ],
          if (risks.isNotEmpty) ...[
            const SizedBox(height: 12),
            const Text('المخاطر وحدود الصفقة', style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700)),
            const SizedBox(height: 6),
            for (final r in risks)
              Padding(
                padding: const EdgeInsets.only(bottom: 4),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Icon(Icons.warning_amber_rounded, size: 15, color: AppColors.amber),
                    const SizedBox(width: 7),
                    Expanded(
                      child: Text(r, style: const TextStyle(fontSize: 12.5, height: 1.6)),
                    ),
                  ],
                ),
              ),
          ],
          const SizedBox(height: 16),
          const Text('مصادر المعلومة', style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700)),
          const SizedBox(height: 8),
          for (final s in sources) _SourceRow(source: s),
          const SizedBox(height: 16),
          Wrap(
            spacing: 10,
            runSpacing: 10,
            children: [
              if (onTrade != null)
                FilledButton.icon(
                  onPressed: onTrade,
                  icon: Icon(isBuy ? Icons.add_shopping_cart : Icons.remove_shopping_cart, size: 18),
                  label: Text(isBuy ? 'تجربة شراء افتراضي' : 'بيع المركز افتراضيًا'),
                ),
              OutlinedButton.icon(
                onPressed: onAnalyze,
                icon: const Icon(Icons.insights_outlined, size: 18),
                label: const Text('تحليل السهم الكامل'),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _VerifiedChip extends StatelessWidget {
  const _VerifiedChip({required this.verified});
  final dynamic verified;

  @override
  Widget build(BuildContext context) {
    final (label, color) = verified == true
        ? ('مطابق TradingView', AppColors.green)
        : verified == false
            ? ('غير مطابق — لا تنفّذ', AppColors.red)
            : ('بدون حكم تحقق', AppColors.muted);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(99),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(
            verified == true ? Icons.verified : Icons.help_outline,
            size: 13,
            color: color,
          ),
          const SizedBox(width: 4),
          Text(label, style: TextStyle(fontSize: 10.5, color: color, fontWeight: FontWeight.w700)),
        ],
      ),
    );
  }
}

class _PlanTile extends StatelessWidget {
  const _PlanTile({required this.label, required this.value, this.sub, this.color});
  final String label;
  final String value;
  final String? sub;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 158,
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: AppColors.surfaceAlt,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: const TextStyle(fontSize: 10.5, color: AppColors.muted)),
          const SizedBox(height: 4),
          Text(
            value,
            style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700, color: color ?? AppColors.text),
            textDirection: TextDirection.rtl,
          ),
          if (sub != null) ...[
            const SizedBox(height: 2),
            Text(sub!, style: const TextStyle(fontSize: 10, color: AppColors.muted)),
          ],
        ],
      ),
    );
  }
}

class _SourceRow extends StatelessWidget {
  const _SourceRow({required this.source});
  final Map<String, dynamic> source;

  IconData get _icon => switch (source['kind']) {
        'prices' => Icons.show_chart,
        'verification' => Icons.verified_outlined,
        'fundamentals' => Icons.account_balance_outlined,
        'news' => Icons.newspaper,
        _ => Icons.tune,
      };

  Future<void> _openUrl() async {
    final url = (source['url'] ?? '').toString();
    if (url.isEmpty) return;
    try {
      await launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication);
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    final isNews = source['kind'] == 'news';
    final title = isNews
        ? '${source['source'] ?? 'خبر'} · ${dateLabel(source['published_at'] as String?)}'
        : '${source['title_ar'] ?? ''}';
    final detail = isNews ? '${source['title_ar'] ?? ''}' : '${source['detail_ar'] ?? ''}';
    final meta = isNews
        ? 'معنويات ${source['sentiment_ar'] ?? 'محايدة'} · تأثير ${source['impact_ar'] ?? 'منخفض'}'
        : (source['at'] != null ? 'بتاريخ ${dateLabel(source['at'] as String?)}' : null);

    return InkWell(
      onTap: isNews && (source['url'] ?? '').toString().isNotEmpty ? _openUrl : null,
      borderRadius: BorderRadius.circular(10),
      child: Container(
        margin: const EdgeInsets.only(bottom: 6),
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
        decoration: BoxDecoration(
          color: AppColors.surfaceAlt.withValues(alpha: 0.6),
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: AppColors.border),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(_icon, size: 16, color: AppColors.blue),
            const SizedBox(width: 9),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    title,
                    style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
                  ),
                  if (detail.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(top: 2),
                      child: Text(
                        detail,
                        style: const TextStyle(fontSize: 11.5, color: AppColors.muted, height: 1.5),
                      ),
                    ),
                  if (meta != null)
                    Padding(
                      padding: const EdgeInsets.only(top: 2),
                      child: Text(meta, style: const TextStyle(fontSize: 10, color: AppColors.muted)),
                    ),
                ],
              ),
            ),
            if (isNews && (source['url'] ?? '').toString().isNotEmpty)
              const Padding(
                padding: EdgeInsets.only(top: 2),
                child: Icon(Icons.open_in_new, size: 14, color: AppColors.muted),
              ),
          ],
        ),
      ),
    );
  }
}

class _AlternativeRow extends StatelessWidget {
  const _AlternativeRow({required this.candidate, required this.onTap});
  final Map<String, dynamic> candidate;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final plans = _map(candidate['plans']);
    final score = _num(candidate['total_score']) ?? 0;
    return AppCard(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
      onTap: onTap,
      child: Row(
        children: [
          SizedBox(width: 46, child: ScoreRing(score: score, action: candidate['action'] as String?, size: 44)),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Text(
                      '${candidate['symbol']}',
                      style: const TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        '${candidate['name_ar'] ?? ''}',
                        style: const TextStyle(fontSize: 12, color: AppColors.muted),
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                    Text(
                      '${money(_num(candidate['price']))} ج.م',
                      style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
                    ),
                  ],
                ),
                const SizedBox(height: 4),
                Text(
                  'دخول ${_zone(candidate)} · وقف ${_pn(candidate['stop_loss'])} · هدف ${_pn(candidate['target1'])}'
                  '${plans['shares'] != null ? ' · ${_qty(plans['shares'])} سهم' : ''}',
                  style: const TextStyle(fontSize: 11, color: AppColors.muted),
                ),
              ],
            ),
          ),
          const SizedBox(width: 6),
          const Icon(Icons.chevron_left, color: AppColors.muted, size: 18),
        ],
      ),
    );
  }
}

class _PositionRow extends StatelessWidget {
  const _PositionRow({required this.advice, required this.onTap});
  final Map<String, dynamic> advice;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final severity = (advice['severity'] as num?)?.toInt() ?? 3;
    final color = severity == 0
        ? AppColors.red
        : severity == 1
            ? AppColors.amber
            : AppColors.green;
    final pnl = _num(advice['unrealized_pnl']) ?? 0;
    return AppCard(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
      onTap: onTap,
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Text(
                      '${advice['symbol']}',
                      style: const TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        '${advice['name_ar'] ?? ''}',
                        style: const TextStyle(fontSize: 12, color: AppColors.muted),
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
                      decoration: BoxDecoration(
                        color: color.withValues(alpha: 0.12),
                        borderRadius: BorderRadius.circular(99),
                      ),
                      child: Text(
                        '${advice['action_ar'] ?? ''}',
                        style: TextStyle(fontSize: 10.5, color: color, fontWeight: FontWeight.w700),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 5),
                Text(
                  '${_qty(advice['quantity'])} سهم · شراء ${money(_num(advice['avg_price']))} · حالي '
                  '${money(_num(advice['current_price']))} · قيمة ${money(_num(advice['market_value']))} ج.م · '
                  '${_signedMoney(pnl)} ج.م (${pct(_num(advice['pnl_pct']))})',
                  style: TextStyle(
                    fontSize: 11.5,
                    color: pnl >= 0 ? AppColors.green : AppColors.red,
                    height: 1.5,
                  ),
                ),
                const SizedBox(height: 3),
                Text(
                  '${advice['note_ar'] ?? ''}',
                  style: const TextStyle(fontSize: 11, color: AppColors.muted, height: 1.5),
                ),
              ],
            ),
          ),
          const Icon(Icons.chevron_left, color: AppColors.muted, size: 18),
        ],
      ),
    );
  }
}

class _MethodCard extends StatelessWidget {
  const _MethodCard({
    required this.methodology,
    required this.disclaimer,
    required this.dataStatus,
  });
  final String methodology;
  final String disclaimer;
  final Map<String, dynamic> dataStatus;

  @override
  Widget build(BuildContext context) {
    final verification = _map(dataStatus['verification']);
    final lastUpdate = timeAgo(dataStatus['last_update'] as String?);
    final endDate = (dataStatus['data_end_date'] ?? '').toString();
    final updateLabel = lastUpdate.isNotEmpty ? lastUpdate : (endDate.isEmpty ? '—' : endDate);
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(Icons.info_outline, size: 18, color: AppColors.blue),
              const SizedBox(width: 8),
              const Text('كيف يصل المرشد إلى قراره؟', style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700)),
            ],
          ),
          const SizedBox(height: 8),
          Text(methodology, style: const TextStyle(fontSize: 12.5, color: AppColors.muted, height: 1.7)),
          const SizedBox(height: 8),
          Text(
            'آخر تحديث للبيانات: $updateLabel · '
            'تحقق: ${verification['verified'] ?? '—'}/${verification['total'] ?? '—'} · '
            'المصدر: ${dataStatus['provider'] ?? '—'}',
            style: const TextStyle(fontSize: 11, color: AppColors.muted, height: 1.6),
          ),
          const SizedBox(height: 10),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: AppColors.amberSoft,
              borderRadius: BorderRadius.circular(12),
            ),
            child: Text(
              disclaimer,
              style: const TextStyle(fontSize: 11.5, color: AppColors.amber, height: 1.7),
            ),
          ),
        ],
      ),
    );
  }
}

Map<String, dynamic> _map(dynamic v) =>
    v is Map ? v.cast<String, dynamic>() : const <String, dynamic>{};

List<dynamic> _list(dynamic v) => v is List ? v : const [];

double? _num(dynamic v) => v is num ? v.toDouble() : null;

List<String> _strings(dynamic v) =>
    v is List ? v.map((e) => e.toString()).toList() : const [];

String _qty(dynamic v) {
  final n = _num(v);
  if (n == null) return '—';
  return n == n.roundToDouble() ? n.toStringAsFixed(0) : n.toStringAsFixed(2);
}

String _signedMoney(double? v) {
  if (v == null) return '—';
  return '${v >= 0 ? '+' : ''}${money(v)}';
}

String _pn(dynamic v) {
  final n = _num(v);
  return n == null ? '—' : '${money(n)} ج.م';
}

String _zone(Map<String, dynamic> c) {
  final low = _num(c['entry_low']);
  final high = _num(c['entry_high']);
  if (low == null || high == null) return '—';
  return '${money(low)}–${money(high)}';
}

String _rr(dynamic v) {
  final n = _num(v);
  return n == null ? '—' : n.toStringAsFixed(2);
}

String _trendAr(dynamic trend) => switch (trend) {
      'up' => 'صاعد',
      'down' => 'هابط',
      _ => 'عرضي',
    };
