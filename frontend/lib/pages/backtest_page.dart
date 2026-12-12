import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/format.dart';
import '../core/smooth_scroll.dart';
import '../core/theme.dart';
import '../state/app_state.dart';
import '../widgets/common.dart';
import '../widgets/page_header.dart';
import '../widgets/price_chart.dart';

class BacktestPage extends StatefulWidget {
  const BacktestPage({super.key});

  @override
  State<BacktestPage> createState() => _BacktestPageState();
}

class _BacktestPageState extends State<BacktestPage> {
  List<Map<String, dynamic>> _stocks = const [];
  String? _symbol;
  final _capital = TextEditingController(text: '100000');
  final _stop = TextEditingController(text: '2.0');
  final _target = TextEditingController(text: '2.0');
  final _hold = TextEditingController(text: '20');
  final _buyTh = TextEditingController(text: '62');
  final _sellTh = TextEditingController(text: '40');
  DateTime? _splitDate;
  bool _running = false;
  String? _error;
  Map<String, dynamic>? _result;
  bool _loadingStocks = true;

  @override
  void initState() {
    super.initState();
    _loadStocks();
  }

  @override
  void dispose() {
    _capital.dispose();
    _stop.dispose();
    _target.dispose();
    _hold.dispose();
    _buyTh.dispose();
    _sellTh.dispose();
    super.dispose();
  }

  Future<void> _loadStocks() async {
    try {
      final data = await context.read<AppState>().api.stocks(pageSize: 500);
      final rows = (data['items'] as List).cast<Map<String, dynamic>>();
      if (!mounted) return;
      setState(() {
        _stocks = rows;
        _symbol = rows.isNotEmpty ? rows.first['symbol'] as String : null;
        _loadingStocks = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.toString();
        _loadingStocks = false;
      });
    }
  }

  String get _selectedLabel {
    if (_symbol == null) return 'اختر السهم';
    final matches = _stocks.where((s) => s['symbol'] == _symbol);
    final name = matches.isEmpty ? '' : (matches.first['name_ar'] ?? '').toString();
    return name.isEmpty ? _symbol! : '$_symbol — $name';
  }

  Future<void> _pickStock() async {
    final chosen = await showDialog<String>(
      context: context,
      builder: (_) => _StockPickerDialog(stocks: _stocks, selected: _symbol),
    );
    if (chosen != null && mounted) setState(() => _symbol = chosen);
  }

  Future<void> _run() async {
    if (_symbol == null) return;
    setState(() {
      _running = true;
      _error = null;
      _result = null;
    });
    try {
      final payload = <String, dynamic>{
        'symbol': _symbol,
        'capital': double.tryParse(_capital.text) ?? 100000,
        'stop_atr': double.tryParse(_stop.text) ?? 2.0,
        'target_atr': double.tryParse(_target.text) ?? 2.0,
        'max_hold_days': int.tryParse(_hold.text) ?? 20,
        'buy_threshold': double.tryParse(_buyTh.text) ?? 62,
        'sell_threshold': double.tryParse(_sellTh.text) ?? 40,
        if (_splitDate != null)
          'split_date': _splitDate!.toIso8601String().substring(0, 10),
      };
      final res = await context.read<AppState>().api.backtest(payload);
      if (!mounted) return;
      setState(() {
        _result = res;
        _running = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.toString();
        _running = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return SmoothScrollView(
      storageKey: 'backtest',
      padding: const EdgeInsets.fromLTRB(20, 24, 20, 40),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 1180),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const PageHeader(
                title: 'الاختبار التاريخي',
                subtitle:
                    'اختبر منطق الإشارات على بيانات سابقة — بدون أي تداول حقيقي',
              ),
              const DemoBanner(compact: true),
              const SizedBox(height: 16),
              AppCard(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const SectionHeader(
                      title: 'إعدادات الاختبار',
                      subtitle:
                          'الإعدادات الافتراضية تعكس منطق الإشارات الحالي',
                    ),
                    if (_loadingStocks)
                      const LoadingView(label: 'جارٍ تحميل قائمة الأسهم...')
                    else if (_stocks.isEmpty)
                      EmptyState(
                        icon: Icons.error_outline,
                        title: 'لا توجد أسهم متاحة',
                        subtitle: _error,
                      )
                    else ...[
                      Wrap(
                        spacing: 12,
                        runSpacing: 12,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          SizedBox(
                            width: 230,
                            child: InkWell(
                              borderRadius: BorderRadius.circular(12),
                              onTap: _loadingStocks ? null : _pickStock,
                              child: InputDecorator(
                                decoration: const InputDecoration(
                                  labelText: 'السهم',
                                  suffixIcon: Icon(Icons.arrow_drop_down),
                                ),
                                child: Text(
                                  _selectedLabel,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(fontSize: 12.5),
                                ),
                              ),
                            ),
                          ),
                          SizedBox(
                            width: 170,
                            child: TextField(
                              controller: _capital,
                              keyboardType: TextInputType.number,
                              decoration: const InputDecoration(
                                labelText: 'رأس المال (ج.م)',
                              ),
                            ),
                          ),
                          OutlinedButton.icon(
                            onPressed: () async {
                              final picked = await showDatePicker(
                                context: context,
                                firstDate: DateTime(2023, 1, 1),
                                lastDate: DateTime.now(),
                                initialDate:
                                    _splitDate ??
                                    DateTime.now().subtract(
                                      const Duration(days: 180),
                                    ),
                                helpText: 'تاريخ تقسيم التدريب/الاختبار',
                              );
                              if (picked != null) {
                                setState(() => _splitDate = picked);
                              }
                            },
                            icon: const Icon(Icons.event, size: 16),
                            label: Text(
                              _splitDate == null
                                  ? 'تقسيم الفترات (اختياري)'
                                  : dateLabel(_splitDate!.toIso8601String()),
                            ),
                          ),
                          FilledButton.icon(
                            onPressed: _running ? null : _run,
                            icon: _running
                                ? const SizedBox(
                                    width: 16,
                                    height: 16,
                                    child: CircularProgressIndicator(
                                      strokeWidth: 2,
                                      color: Colors.black,
                                    ),
                                  )
                                : const Icon(Icons.play_arrow, size: 18),
                            label: Text(
                              _running ? 'جارٍ التشغيل...' : 'تشغيل الاختبار',
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 8),
                      ExpansionTile(
                        title: const Text(
                          'إعدادات متقدمة',
                          style: TextStyle(
                            fontSize: 13,
                            color: AppColors.muted,
                          ),
                        ),
                        tilePadding: EdgeInsets.zero,
                        childrenPadding: const EdgeInsets.only(top: 4),
                        iconColor: AppColors.muted,
                        children: [
                          Wrap(
                            spacing: 12,
                            runSpacing: 12,
                            children: [
                              _smallField(_buyTh, 'عتبة الشراء'),
                              _smallField(_sellTh, 'عتبة البيع'),
                              _smallField(_stop, 'وقف الخسارة (×ATR)'),
                              _smallField(_target, 'الهدف (×ATR)'),
                              _smallField(_hold, 'أقصى مدة احتفاظ (جلسات)'),
                            ],
                          ),
                        ],
                      ),
                      if (_error != null) ...[
                        const SizedBox(height: 10),
                        Text(
                          _error!,
                          style: const TextStyle(
                            color: AppColors.red,
                            fontSize: 12.5,
                          ),
                        ),
                      ],
                    ],
                  ],
                ),
              ),
              const SizedBox(height: 16),
              const _HowItWorks(),
              if (_result != null) ...[
                const SizedBox(height: 18),
                _ResultsView(result: _result!),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _smallField(TextEditingController c, String label) {
    return SizedBox(
      width: 175,
      child: TextField(
        controller: c,
        keyboardType: const TextInputType.numberWithOptions(decimal: true),
        decoration: InputDecoration(labelText: label),
      ),
    );
  }
}

class _HowItWorks extends StatelessWidget {
  const _HowItWorks();

  static const _items = <(IconData, String, String)>[
    (
      Icons.schedule,
      'التنفيذ',
      'الدخول بسعر افتتاح الجلسة التالية للإشارة، وليس بسعر إغلاق يوم الإشارة.',
    ),
    (
      Icons.straighten,
      'الخروج',
      'وقف خسارة أو هدف محسوب بمسافة ATR، أو انتهاء مدة الاحتفاظ.',
    ),
    (
      Icons.payments_outlined,
      'التكاليف',
      'عمولة 0.15% لكل جانب وانزلاق سعري 0.05% في كل صفقة.',
    ),
    (
      Icons.visibility_off_outlined,
      'منع الاستشراف',
      'القرار يعتمد على البيانات المتاحة حتى تاريخه فقط دون أي بيانات مستقبلية.',
    ),
  ];

  @override
  Widget build(BuildContext context) {
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const SectionHeader(
            title: 'كيف يعمل الاختبار؟',
            subtitle: 'منهجية محافظة قريبة من التنفيذ الواقعي',
          ),
          for (final (icon, title, desc) in _items)
            Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Icon(icon, size: 16, color: AppColors.green),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text.rich(
                      TextSpan(
                        children: [
                          TextSpan(
                            text: '$title: ',
                            style: const TextStyle(
                              fontWeight: FontWeight.w700,
                              fontSize: 12.5,
                            ),
                          ),
                          TextSpan(
                            text: desc,
                            style: const TextStyle(
                              fontSize: 12.5,
                              color: AppColors.muted,
                              height: 1.5,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

class _ResultsView extends StatelessWidget {
  const _ResultsView({required this.result});
  final Map<String, dynamic> result;

  @override
  Widget build(BuildContext context) {
    final stats =
        (result['stats'] as Map?)?.cast<String, dynamic>() ?? const {};
    final curve = (result['equity_curve'] as List?)?.cast<Map>() ?? const [];
    final trades = (result['trades'] as List?)?.cast<Map>() ?? const [];
    final params =
        (result['params'] as Map?)?.cast<String, dynamic>() ?? const {};
    final totalReturn = (stats['total_return_pct'] as num?)?.toDouble() ?? 0;
    final strategyVersion = result['strategy_version']?.toString();
    final limitations =
        (result['limitations_ar'] as List?)?.map((e) => e.toString()).toList() ??
        const <String>[];
    final missing =
        (result['components_missing'] as List?)
            ?.map((e) => e.toString())
            .toList() ??
        const <String>[];
    final technicalOnly = (result['technical_only'] as bool?) ?? true;
    final oosEnabled =
        (result['oos_enabled'] as bool?) ??
        (result['in_sample'] != null && result['out_sample'] != null);
    final benchmarkNote = result['benchmark_note_ar']?.toString();

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SectionHeader(
          title: 'نتيجة ${result['symbol']}',
          subtitle:
              'الفترة ${params['start_date']} إلى ${params['end_date']} · رأس المال ${money(params['capital'] as num?)} ج.م',
        ),
        Padding(
          padding: const EdgeInsets.only(bottom: 12),
          child: Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              if (strategyVersion != null && strategyVersion.isNotEmpty)
                _chip('الاستراتيجية: $strategyVersion', AppColors.muted),
              if (technicalOnly)
                _chip('فني فقط — بدون أساسيات أو أخبار', AppColors.amber),
              _chip(
                oosEnabled
                    ? 'اختبار خارج العينة: مفعّل'
                    : 'اختبار خارج العينة: غير مفعّل',
                oosEnabled ? AppColors.green : AppColors.amber,
              ),
            ],
          ),
        ),
        if (technicalOnly)
          Container(
            margin: const EdgeInsets.only(bottom: 12),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: AppColors.amberSoft,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(
                color: AppColors.amber.withValues(alpha: 0.3),
              ),
            ),
            child: Text(
              oosEnabled
                  ? 'هذا الاختبار يعيد تمثيل المكوّن الفني فقط: لا توجد لقطات تاريخية للأساسيات أو الأخبار، '
                      'والنتائج محسوبة على بيانات الماضي ولا تعني ضمان ربح مستقبلي.'
                  : 'هذا الاختبار يعيد تمثيل المكوّن الفني فقط، ولم يُفعّل فصل فترة الاختبار خارج العينة. '
                      'لنتيجة أكثر تحفظًا اختر «تقسيم الفترات» قبل التشغيل.',
              style: const TextStyle(
                fontSize: 12,
                color: AppColors.amber,
                height: 1.6,
              ),
            ),
          ),
        ResponsiveWrap(
          minWidth: 170,
          children: [
            MetricTile(
              label: 'صافي العائد',
              value: pct(stats['total_return_pct'] as num?),
              icon: Icons.trending_up,
              color: totalReturn >= 0 ? AppColors.green : AppColors.red,
            ),
            MetricTile(
              label: 'نسبة الصفقات الرابحة',
              value: pct(stats['win_rate'] as num?, digits: 1),
              icon: Icons.percent,
              color: AppColors.blue,
            ),
            MetricTile(
              label: 'معامل الربح',
              value: (stats['profit_factor'] ?? '—').toString(),
              sub: 'ربح إجمالي / خسارة إجمالية',
              icon: Icons.balance,
              color: AppColors.amber,
            ),
            MetricTile(
              label: 'أقصى تراجع',
              value: pct(stats['max_drawdown_pct'] as num?, digits: 1),
              icon: Icons.south_east,
              color: AppColors.red,
            ),
            MetricTile(
              label: 'عدد الصفقات',
              value: '${stats['trades'] ?? 0}',
              sub: 'متوسط الاحتفاظ ${stats['avg_hold_days'] ?? '—'} جلسة',
              icon: Icons.receipt_long,
              color: AppColors.blue,
            ),
            MetricTile(
              label: 'متوسط عائد الصفقة',
              value: pct(stats['avg_return_pct'] as num?),
              icon: Icons.show_chart,
              color: AppColors.green,
            ),
          ],
        ),
        const SizedBox(height: 16),
        AppCard(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const SectionHeader(
                title: 'منحنى رأس المال',
                subtitle: 'قيمة المحفظة يومًا بيوم أثناء الاختبار',
              ),
              PriceLineChart(
                dates: curve.map((e) => e['date'].toString()).toList(),
                values: curve
                    .map((e) => (e['equity'] as num).toDouble())
                    .toList(),
                color: totalReturn >= 0 ? AppColors.green : AppColors.red,
                height: 260,
              ),
            ],
          ),
        ),
        const SizedBox(height: 16),
        LayoutBuilder(
          builder: (context, c) {
            final inSample = (result['in_sample'] as Map?)
                ?.cast<String, dynamic>();
            final outSample = (result['out_sample'] as Map?)
                ?.cast<String, dynamic>();
            if (inSample == null || outSample == null) {
              return const SizedBox.shrink();
            }
            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const SectionHeader(
                  title: 'فصل فترات التدريب عن الاختبار',
                  subtitle:
                      'حتى لا تُقيّم الاستراتيجية على بيانات ضبطتها عليها',
                ),
                Row(
                  children: [
                    Expanded(child: _periodCard('فترة التدريب', inSample)),
                    const SizedBox(width: 12),
                    Expanded(
                      child: _periodCard(
                        'فترة الاختبار (خارج العينة)',
                        outSample,
                      ),
                    ),
                  ],
                ),
              ],
            );
          },
        ),
        const SizedBox(height: 16),
        AppCard(
          padding: EdgeInsets.zero,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Padding(
                padding: EdgeInsets.fromLTRB(18, 18, 18, 6),
                child: SectionHeader(
                  title: 'أحدث الصفقات',
                  subtitle: 'أول 20 صفقة من النتائج',
                ),
              ),
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: DataTable(
                  headingTextStyle: const TextStyle(
                    fontSize: 11.5,
                    color: AppColors.muted,
                    fontWeight: FontWeight.w700,
                  ),
                  dataTextStyle: const TextStyle(
                    fontSize: 11.5,
                    color: AppColors.text,
                  ),
                  columns: const [
                    DataColumn(label: Text('الدخول')),
                    DataColumn(label: Text('الخروج')),
                    DataColumn(label: Text('سعر الدخول')),
                    DataColumn(label: Text('سعر الخروج')),
                    DataColumn(label: Text('الكمية')),
                    DataColumn(label: Text('العائد')),
                    DataColumn(label: Text('السبب')),
                  ],
                  rows: [
                    for (final t in trades.take(20))
                      DataRow(
                        cells: [
                          DataCell(Text(t['entry_date'].toString())),
                          DataCell(Text(t['exit_date'].toString())),
                          DataCell(
                            Text(money((t['entry_price'] as num?)?.toDouble())),
                          ),
                          DataCell(
                            Text(money((t['exit_price'] as num?)?.toDouble())),
                          ),
                          DataCell(Text('${t['quantity']}')),
                          DataCell(
                            Text(
                              pct(t['return_pct'] as num?),
                              style: TextStyle(
                                color: ((t['return_pct'] as num?) ?? 0) >= 0
                                    ? AppColors.green
                                    : AppColors.red,
                              ),
                            ),
                          ),
                          DataCell(Text(t['exit_reason'].toString())),
                        ],
                      ),
                  ],
                ),
              ),
              const SizedBox(height: 10),
            ],
          ),
        ),
        const SizedBox(height: 14),
        if (limitations.isNotEmpty)
          AppCard(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const SectionHeader(
                  title: 'حدود هذا الاختبار',
                  subtitle: 'ما لا تستطيع المحاكاة التاريخية تمثيله بدقة',
                ),
                for (final line in limitations)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 8),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Icon(
                          Icons.info_outline,
                          size: 15,
                          color: AppColors.amber,
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Text(
                            line,
                            style: const TextStyle(
                              fontSize: 12.5,
                              color: AppColors.muted,
                              height: 1.5,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                if (missing.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text(
                      'مكوّنات غير متاحة تاريخيًا: ${missing.join(' · ')}',
                      style: const TextStyle(
                        fontSize: 12,
                        color: AppColors.muted,
                      ),
                    ),
                  ),
                if (benchmarkNote != null && benchmarkNote.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Text(
                      benchmarkNote,
                      style: const TextStyle(
                        fontSize: 12,
                        color: AppColors.muted,
                        height: 1.5,
                      ),
                    ),
                  ),
              ],
            ),
          ),
        const SizedBox(height: 14),
        Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            color: AppColors.amberSoft,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: AppColors.amber.withValues(alpha: 0.3)),
          ),
          child: Text(
            (result['disclaimer_ar'] ?? '').toString(),
            style: const TextStyle(
              fontSize: 12,
              color: AppColors.amber,
              height: 1.6,
            ),
          ),
        ),
      ],
    );
  }

  Widget _chip(String text, Color color) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: AppColors.surfaceAlt,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: color.withValues(alpha: 0.4)),
      ),
      child: Text(text, style: TextStyle(fontSize: 11.5, color: color)),
    );
  }

  Widget _periodCard(String title, Map<String, dynamic> s) {
    return AppCard(
      padding: const EdgeInsets.all(14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            title,
            style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5),
          ),
          const SizedBox(height: 8),
          InfoRow(label: 'صفقات', value: '${s['trades'] ?? 0}'),
          InfoRow(
            label: 'نسبة النجاح',
            value: pct(s['win_rate'] as num?, digits: 1),
          ),
          InfoRow(
            label: 'صافي العائد',
            value: pct(s['total_return_pct'] as num?),
          ),
          InfoRow(
            label: 'أقصى تراجع',
            value: pct(s['max_drawdown_pct'] as num?, digits: 1),
          ),
        ],
      ),
    );
  }
}

class _StockPickerDialog extends StatefulWidget {
  const _StockPickerDialog({required this.stocks, this.selected});
  final List<Map<String, dynamic>> stocks;
  final String? selected;

  @override
  State<_StockPickerDialog> createState() => _StockPickerDialogState();
}

class _StockPickerDialogState extends State<_StockPickerDialog> {
  String _query = '';

  @override
  Widget build(BuildContext context) {
    final q = _query.trim().toLowerCase();
    final rows = q.isEmpty
        ? widget.stocks
        : widget.stocks
            .where((s) => '${s['symbol']} ${s['name_ar']} ${s['name']}'.toLowerCase().contains(q))
            .toList();
    return AlertDialog(
      backgroundColor: AppColors.surface,
      title: const Text('اختر السهم', style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700)),
      content: SizedBox(
        width: 420,
        height: 440,
        child: Column(
          children: [
            TextField(
              decoration: const InputDecoration(
                hintText: 'ابحث بالرمز أو الاسم...',
                prefixIcon: Icon(Icons.search),
              ),
              onChanged: (v) => setState(() => _query = v),
            ),
            const SizedBox(height: 10),
            Expanded(
              child: rows.isEmpty
                  ? const EmptyState(icon: Icons.search_off, title: 'لا توجد نتائج')
                  : ListView.builder(
                      itemCount: rows.length,
                      itemBuilder: (c, i) {
                        final s = rows[i];
                        final selected = s['symbol'] == widget.selected;
                        return ListTile(
                          dense: true,
                          leading: Icon(
                            selected ? Icons.check_circle : Icons.circle_outlined,
                            size: 18,
                            color: selected ? AppColors.green : AppColors.muted,
                          ),
                          title: Text(
                            '${s['symbol']} — ${s['name_ar']}',
                            style: const TextStyle(fontSize: 13),
                          ),
                          onTap: () => Navigator.pop(context, s['symbol'] as String),
                        );
                      },
                    ),
            ),
          ],
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('إلغاء')),
      ],
    );
  }
}
