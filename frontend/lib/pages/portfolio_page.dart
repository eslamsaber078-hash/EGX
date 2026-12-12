import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/format.dart';
import '../core/smooth_scroll.dart';
import '../core/theme.dart';
import '../state/app_state.dart';
import '../widgets/common.dart';
import '../widgets/page_header.dart';
import '../widgets/trade_dialog.dart';

class PortfolioPage extends StatefulWidget {
  const PortfolioPage({super.key});

  @override
  State<PortfolioPage> createState() => _PortfolioPageState();
}

class _PortfolioPageState extends State<PortfolioPage> {
  Map<String, dynamic>? _data;
  bool _loading = true;
  String? _error;
  bool _busy = false;
  Timer? _autoTimer;
  DateTime? _lastAutoRefresh;

  ApiClient get _api => context.read<AppState>().api;

  @override
  void initState() {
    super.initState();
    _fetch();
    _autoTimer = Timer.periodic(
      const Duration(seconds: 60),
      (_) => _silentRefresh(),
    );
  }

  @override
  void dispose() {
    _autoTimer?.cancel();
    super.dispose();
  }

  Future<void> _silentRefresh() async {
    if (_loading || _busy || !mounted) return;
    try {
      final d = await _api.portfolio();
      if (!mounted) return;
      setState(() {
        _data = d;
        _error = null;
        _lastAutoRefresh = DateTime.now();
      });
    } catch (_) {
      // Keep the last good snapshot; the manual retry path surfaces errors.
    }
  }

  Future<void> _fetch() async {
    if (!mounted) return;
    final api = _api;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final d = await api.portfolio();
      if (!mounted) return;
      setState(() {
        _data = d;
        _loading = false;
        _lastAutoRefresh = DateTime.now();
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.toString();
        _loading = false;
      });
    }
  }

  Future<void> _openTrade({
    String? symbol,
    double? price,
    String side = 'BUY',
  }) async {
    final state = context.read<AppState>();
    final api = state.api;
    final done = await showTradeDialog(
      context,
      api,
      symbol: symbol,
      price: price,
      side: side,
    );
    if (done == true && mounted) {
      await _fetch();
      if (mounted) {
        await state.reload();
      }
    }
  }

  Future<void> _sell(Map<String, dynamic> position) async {
    final state = context.read<AppState>();
    final api = state.api;
    final qty = (position['quantity'] as num).toDouble();
    final confirm = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        backgroundColor: AppColors.surface,
        title: Text('بيع ${position['symbol']}'),
        content: Text(
          'سيتم بيع ${qty.toStringAsFixed(0)} سهم بسعر السوق الأخير (${money((position['current_price'] as num?)?.toDouble())} ج.م). هذه صفقة افتراضية فقط.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(c, false),
            child: const Text('إلغاء'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: AppColors.red,
              foregroundColor: Colors.white,
            ),
            onPressed: () => Navigator.pop(c, true),
            child: const Text('تأكيد البيع'),
          ),
        ],
      ),
    );
    if (confirm != true || !mounted) return;
    setState(() => _busy = true);
    try {
      await api.trade(
        position['symbol'] as String,
        'SELL',
        qty,
        price: (position['current_price'] as num?)?.toDouble(),
      );
      if (!mounted) return;
      await _fetch();
      await state.reload();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('تم بيع المركز افتراضيًا.')),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('$e')));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _reset() async {
    final state = context.read<AppState>();
    final api = state.api;
    final confirm = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        backgroundColor: AppColors.surface,
        title: const Text('تصفير المحفظة'),
        content: const Text(
          'سيتم حذف جميع المراكز والعمليات الافتراضية والبدء من مليون جنيه تجريبي. لا يمكن التراجع.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(c, false),
            child: const Text('إلغاء'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: AppColors.red,
              foregroundColor: Colors.white,
            ),
            onPressed: () => Navigator.pop(c, true),
            child: const Text('تصفير'),
          ),
        ],
      ),
    );
    if (confirm != true || !mounted) return;
    setState(() => _busy = true);
    try {
      await api.resetPortfolio();
      if (!mounted) return;
      await _fetch();
      await state.reload();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('$e')));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return SmoothScrollView(
      storageKey: 'portfolio',
      padding: const EdgeInsets.fromLTRB(20, 24, 20, 40),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 1280),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              PageHeader(
                title: 'المحفظة الافتراضية',
                subtitle:
                    'لتجربة القرارات وقياس الأداء — لا يتم إرسال أي أوامر حقيقية · تحديث تلقائي كل دقيقة${_lastAutoRefresh == null ? '' : ' (آخر تحديث ${_lastAutoRefresh!.hour.toString().padLeft(2, '0')}:${_lastAutoRefresh!.minute.toString().padLeft(2, '0')})'}',
                actions: [
                  FilledButton.icon(
                    onPressed: _busy ? null : () => _openTrade(side: 'BUY'),
                    icon: const Icon(Icons.add, size: 18),
                    label: const Text('صفقة جديدة'),
                  ),
                  NavIconButton(
                    icon: Icons.delete_outline,
                    tooltip: 'تصفير المحفظة',
                    onPressed: _busy ? null : _reset,
                  ),
                ],
              ),
              const DemoBanner(compact: true),
              const SizedBox(height: 16),
              if (_loading)
                const Padding(
                  padding: EdgeInsets.only(top: 40),
                  child: LoadingView(),
                )
              else if (_error != null)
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
    final positions =
        (d['positions'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final txs =
        (d['transactions'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final pnl = (d['total_pnl'] as num?)?.toDouble() ?? 0;

    return [
      ResponsiveWrap(
        minWidth: 190,
        children: [
          MetricTile(
            label: 'قيمة المحفظة',
            value: '${money((d['equity'] as num?)?.toDouble())} ج.م',
            sub: 'نقدية + قيمة المراكز',
            icon: Icons.account_balance_wallet,
            color: AppColors.blue,
          ),
          MetricTile(
            label: 'النقدية المتاحة',
            value: '${money((d['cash'] as num?)?.toDouble())} ج.م',
            sub: 'من ${money(d['start_cash'] as num?)} ج.م',
            icon: Icons.payments_outlined,
            color: AppColors.green,
          ),
          MetricTile(
            label: 'قيمة المراكز',
            value: '${money((d['market_value'] as num?)?.toDouble())} ج.م',
            sub: 'التكلفة ${money((d['cost_basis'] as num?)?.toDouble())}',
            icon: Icons.pie_chart_outline,
            color: AppColors.amber,
          ),
          MetricTile(
            label: 'ربح/خسارة غير محقق',
            value: '${money((d['unrealized_pnl'] as num?)?.toDouble())} ج.م',
            sub: 'مراكز مفتوحة',
            icon: Icons.show_chart,
            color: ((d['unrealized_pnl'] as num?) ?? 0) >= 0
                ? AppColors.green
                : AppColors.red,
          ),
          MetricTile(
            label: 'ربح/خسارة محقق',
            value: '${money((d['realized_pnl'] as num?)?.toDouble())} ج.م',
            sub: 'من عمليات مغلقة',
            icon: Icons.verified_outlined,
            color: ((d['realized_pnl'] as num?) ?? 0) >= 0
                ? AppColors.green
                : AppColors.red,
          ),
          MetricTile(
            label: 'إجمالي العائد',
            value: pct(d['return_pct'] as num?),
            sub: 'إجمالي الربح ${money(pnl)} ج.م',
            icon: Icons.trending_up,
            color: pnl >= 0 ? AppColors.green : AppColors.red,
          ),
        ],
      ),
      const SizedBox(height: 22),
      SectionHeader(
        title: 'المراكز المفتوحة',
        subtitle: 'تُقيّم بآخر سعر إغلاق متاح',
      ),
      if (positions.isEmpty)
        AppCard(
          child: Column(
            children: [
              const EmptyState(
                icon: Icons.work_outline,
                title: 'لا توجد مراكز مفتوحة',
                subtitle: 'ابدأ بصفقة افتراضية لتجربة خطة التداول.',
              ),
              FilledButton.icon(
                onPressed: () => _openTrade(side: 'BUY'),
                icon: const Icon(Icons.add),
                label: const Text('شراء افتراضي'),
              ),
            ],
          ),
        )
      else
        for (final p in positions)
          Padding(
            padding: const EdgeInsets.only(bottom: 10),
            child: AppCard(
              padding: const EdgeInsets.all(16),
              child: LayoutBuilder(
                builder: (context, c) {
                  final pnlPct = (p['pnl_pct'] as num?)?.toDouble() ?? 0;
                  final pnlValue =
                      (p['unrealized_pnl'] as num?)?.toDouble() ?? 0;
                  return Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  '${p['symbol']}',
                                  style: const TextStyle(
                                    fontSize: 16,
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                                Text(
                                  p['name_ar'] ?? '',
                                  style: const TextStyle(
                                    fontSize: 11.5,
                                    color: AppColors.muted,
                                  ),
                                ),
                              ],
                            ),
                          ),
                          Column(
                            crossAxisAlignment: CrossAxisAlignment.end,
                            children: [
                              Text(
                                '${money(p['market_value'] as num?)} ج.م',
                                style: const TextStyle(
                                  fontWeight: FontWeight.w700,
                                  fontSize: 15,
                                ),
                              ),
                              Text(
                                '${pnlValue >= 0 ? '+' : ''}${money(pnlValue)} ج.م (${pct(pnlPct)})',
                                style: TextStyle(
                                  fontSize: 11.5,
                                  color: pnlValue >= 0
                                      ? AppColors.green
                                      : AppColors.red,
                                ),
                              ),
                            ],
                          ),
                        ],
                      ),
                      const SizedBox(height: 10),
                      Wrap(
                        spacing: 18,
                        runSpacing: 6,
                        children: [
                          _positionStat(
                            'الكمية',
                            (p['quantity'] as num?)?.toStringAsFixed(0) ?? '—',
                          ),
                          _positionStat(
                            'متوسط الشراء',
                            money(p['avg_price'] as num?),
                          ),
                          _positionStat(
                            'قيمة الشراء',
                            '${money(p['cost_basis'] as num?)} ج.م',
                          ),
                          _positionStat(
                            'السعر الحالي',
                            money(p['current_price'] as num?),
                          ),
                          _positionStat(
                            'القيمة الحالية',
                            '${money(p['market_value'] as num?)} ج.م',
                          ),
                          _positionStat(
                            'الوزن',
                            pct(p['weight_pct'] as num?, digits: 1),
                          ),
                          _positionStat(
                            'محقق',
                            money(p['realized_pnl'] as num?),
                          ),
                        ],
                      ),
                      const Align(
                        alignment: Alignment.centerLeft,
                        child: SizedBox(height: 6),
                      ),
                      Row(
                        mainAxisAlignment: MainAxisAlignment.end,
                        children: [
                          OutlinedButton.icon(
                            onPressed: _busy ? null : () => _sell(p),
                            icon: const Icon(
                              Icons.remove_circle_outline,
                              size: 16,
                              color: AppColors.red,
                            ),
                            label: const Text(
                              'بيع الكل',
                              style: TextStyle(color: AppColors.red),
                            ),
                          ),
                          const SizedBox(width: 8),
                          OutlinedButton.icon(
                            onPressed: _busy
                                ? null
                                : () => _openTrade(
                                    symbol: p['symbol'] as String,
                                    price: (p['current_price'] as num?)
                                        ?.toDouble(),
                                    side: 'BUY',
                                  ),
                            icon: const Icon(
                              Icons.add,
                              size: 16,
                              color: AppColors.green,
                            ),
                            label: const Text(
                              'زيادة',
                              style: TextStyle(color: AppColors.green),
                            ),
                          ),
                        ],
                      ),
                    ],
                  );
                },
              ),
            ),
          ),
      const SizedBox(height: 18),
      SectionHeader(
        title: 'سجل العمليات',
        subtitle: 'كل العمليات افتراضية ومسجلة محليًا',
      ),
      if (txs.isEmpty)
        const AppCard(
          child: EmptyState(
            icon: Icons.receipt_long,
            title: 'لا توجد عمليات بعد',
          ),
        )
      else
        AppCard(
          padding: EdgeInsets.zero,
          child: Column(
            children: [
              for (var i = 0; i < txs.length; i++) ...[
                ListTile(
                  leading: CircleAvatar(
                    radius: 16,
                    backgroundColor: (txs[i]['side'] == 'BUY'
                        ? AppColors.greenSoft
                        : AppColors.redSoft),
                    child: Icon(
                      txs[i]['side'] == 'BUY'
                          ? Icons.arrow_downward
                          : Icons.arrow_upward,
                      size: 16,
                      color: txs[i]['side'] == 'BUY'
                          ? AppColors.green
                          : AppColors.red,
                    ),
                  ),
                  title: Text(
                    '${txs[i]['side'] == 'BUY' ? 'شراء' : 'بيع'} ${txs[i]['symbol']} · ${(txs[i]['quantity'] as num).toStringAsFixed(0)} سهم',
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  subtitle: Text(
                    '${money((txs[i]['price'] as num?)?.toDouble())} ج.م · عمولة ${money((txs[i]['fee'] as num?)?.toDouble())} · ${dateLabel(txs[i]['executed_at'] as String?)}',
                    style: const TextStyle(
                      fontSize: 11,
                      color: AppColors.muted,
                    ),
                  ),
                  trailing: Text(
                    (txs[i]['side'] == 'SELL' &&
                            ((txs[i]['realized_pnl'] as num?) ?? 0) != 0)
                        ? '${((txs[i]['realized_pnl'] as num) >= 0 ? '+' : '')}${money((txs[i]['realized_pnl'] as num?)?.toDouble())}'
                        : '',
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w700,
                      color: ((txs[i]['realized_pnl'] as num?) ?? 0) >= 0
                          ? AppColors.green
                          : AppColors.red,
                    ),
                  ),
                ),
                if (i < txs.length - 1) const Divider(height: 1),
              ],
            ],
          ),
        ),
      const SizedBox(height: 16),
      Text(
        (d['note_ar'] ?? '').toString(),
        textAlign: TextAlign.center,
        style: const TextStyle(fontSize: 11, color: AppColors.muted),
      ),
    ];
  }

  Widget _positionStat(String label, String value) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          label,
          style: const TextStyle(fontSize: 10, color: AppColors.muted),
        ),
        Text(
          value,
          style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700),
        ),
      ],
    );
  }
}
