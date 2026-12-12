import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/smooth_scroll.dart';
import '../core/theme.dart';
import '../state/app_state.dart';
import '../widgets/common.dart';
import '../widgets/page_header.dart';
import '../widgets/signal_widgets.dart';
import 'stock_detail_page.dart';

class ScreenerPage extends StatefulWidget {
  const ScreenerPage({super.key});

  @override
  State<ScreenerPage> createState() => _ScreenerPageState();
}

class _ScreenerPageState extends State<ScreenerPage> {
  final TextEditingController _search = TextEditingController();
  String _action = '';
  String _trend = '';
  String _sector = '';
  String _sort = 'score_desc';
  int _page = 1;
  bool _loading = true;
  String? _error;
  Map<String, dynamic>? _data;
  List<Map<String, dynamic>> _sectors = const [];
  int _grandTotal = 0;

  ApiClient get _api => context.read<AppState>().api;

  @override
  void initState() {
    super.initState();
    _loadSectors();
    _fetch();
  }

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  Future<void> _loadSectors() async {
    try {
      final rows = await _api.sectors();
      if (!mounted) return;
      setState(
        () => _sectors = rows
            .map((e) => Map<String, dynamic>.from(e as Map))
            .toList(),
      );
    } catch (_) {}
  }

  Future<void> _fetch() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final data = await _api.stocks(
        search: _search.text,
        action: _action.isEmpty ? null : _action,
        trend: _trend.isEmpty ? null : _trend,
        sector: _sector.isEmpty ? null : _sector,
        sort: _sort,
        page: _page,
        pageSize: 15,
      );
      if (!mounted) return;
      setState(() {
        _data = data;
        _loading = false;
        final hasFilters =
            _action.isNotEmpty ||
            _trend.isNotEmpty ||
            _sector.isNotEmpty ||
            _search.text.trim().isNotEmpty;
        if (!hasFilters) _grandTotal = (data['total'] as num?)?.toInt() ?? 0;
        if (_grandTotal == 0) {
          _grandTotal = (data['total'] as num?)?.toInt() ?? 0;
        }
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.toString();
        _loading = false;
      });
    }
  }

  void _resetFilters() {
    _search.clear();
    setState(() {
      _action = '';
      _trend = '';
      _sector = '';
      _sort = 'score_desc';
      _page = 1;
    });
    _fetch();
  }

  bool get _hasFilters =>
      _action.isNotEmpty ||
      _trend.isNotEmpty ||
      _sector.isNotEmpty ||
      _search.text.trim().isNotEmpty ||
      _sort != 'score_desc';

  @override
  Widget build(BuildContext context) {
    final items =
        (_data?['items'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final total = (_data?['total'] as num?)?.toInt() ?? 0;
    final pages = (_data?['pages'] as num?)?.toInt() ?? 1;
    final shown = items.length;

    return SmoothScrollView(
      storageKey: 'screener',
      padding: const EdgeInsets.fromLTRB(20, 24, 20, 40),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 1280),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              PageHeader(
                title: 'فرز الأسهم',
                subtitle: _hasFilters
                    ? 'عرض $shown من $total نتيجة مطابقة — إجمالي الأسهم $_grandTotal'
                    : 'إجمالي الأسهم المراقبة: ${_data?['total'] ?? '—'}',
              ),
              const DemoBanner(compact: true),
              const SizedBox(height: 14),
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _search,
                      textInputAction: TextInputAction.search,
                      onSubmitted: (_) {
                        _page = 1;
                        _fetch();
                      },
                      decoration: InputDecoration(
                        hintText:
                            'ابحث بالاسم أو الرمز، مثال: COMI أو البنك التجاري',
                        prefixIcon: const Icon(
                          Icons.search,
                          color: AppColors.muted,
                        ),
                        suffixIcon: IconButton(
                          icon: const Icon(
                            Icons.arrow_forward,
                            color: AppColors.green,
                          ),
                          tooltip: 'بحث',
                          onPressed: () {
                            _page = 1;
                            _fetch();
                          },
                        ),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  _ActionFilter(
                    value: _action,
                    onChanged: (v) {
                      setState(() {
                        _action = v;
                        _page = 1;
                      });
                      _fetch();
                    },
                  ),
                  _MenuFilter(
                    label: _trend.isEmpty ? 'كل الاتجاهات' : trendLabel(_trend),
                    options: const [
                      ('', 'كل الاتجاهات'),
                      ('up', 'اتجاه صاعد'),
                      ('down', 'اتجاه هابط'),
                      ('sideways', 'اتجاه عرضي'),
                    ],
                    value: _trend,
                    onChanged: (v) {
                      setState(() {
                        _trend = v;
                        _page = 1;
                      });
                      _fetch();
                    },
                  ),
                  _MenuFilter(
                    label: _sector.isEmpty
                        ? 'كل القطاعات'
                        : '${_sectors.firstWhere((s) => s['key'] == _sector, orElse: () => {'label_ar': _sector})['label_ar']}',
                    options: [
                      ('', 'كل القطاعات'),
                      ..._sectors.map(
                        (s) => (s['key'].toString(), s['label_ar'].toString()),
                      ),
                    ],
                    value: _sector,
                    onChanged: (v) {
                      setState(() {
                        _sector = v;
                        _page = 1;
                      });
                      _fetch();
                    },
                  ),
                  _MenuFilter(
                    label:
                        const {
                          'score_desc': 'الأعلى درجة',
                          'change_desc': 'الأكثر ارتفاعًا',
                          'change_asc': 'الأكثر انخفاضًا',
                          'name': 'الاسم أبجديًا',
                          'volume_desc': 'الأعلى سيولة',
                        }[_sort] ??
                        'الأعلى درجة',
                    options: const [
                      ('score_desc', 'الأعلى درجة'),
                      ('change_desc', 'الأكثر ارتفاعًا'),
                      ('change_asc', 'الأكثر انخفاضًا'),
                      ('name', 'الاسم أبجديًا'),
                      ('volume_desc', 'الأعلى سيولة'),
                    ],
                    value: _sort,
                    onChanged: (v) {
                      setState(() => _sort = v);
                      _fetch();
                    },
                  ),
                  if (_hasFilters)
                    ActionChip(
                      label: const Text(
                        'مسح الفلاتر',
                        style: TextStyle(color: AppColors.amber, fontSize: 12),
                      ),
                      backgroundColor: AppColors.amberSoft,
                      side: BorderSide(
                        color: AppColors.amber.withValues(alpha: 0.4),
                      ),
                      onPressed: _resetFilters,
                    ),
                ],
              ),
              const SizedBox(height: 18),
              if (_loading)
                const Padding(
                  padding: EdgeInsets.only(top: 40),
                  child: LoadingView(label: 'جارٍ فرز الأسهم...'),
                )
              else if (_error != null)
                ErrorView(message: _error!, onRetry: _fetch)
              else if (items.isEmpty)
                AppCard(
                  child: EmptyState(
                    icon: Icons.search_off,
                    title: 'لا توجد أسهم مطابقة',
                    subtitle: 'جرّب تعديل الفلاتر أو مسحها لعرض كل الأسهم.',
                  ),
                )
              else
                Column(
                  children: [
                    for (final item in items)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 10),
                        child: SignalTile(
                          item: item,
                          onTap: () => Navigator.of(context).push(
                            MaterialPageRoute(
                              builder: (_) => StockDetailPage(
                                symbol: item['symbol'] as String,
                              ),
                            ),
                          ),
                        ),
                      ),
                    const SizedBox(height: 8),
                    Row(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        IconButton(
                          onPressed: _page > 1
                              ? () {
                                  setState(() => _page -= 1);
                                  _fetch();
                                }
                              : null,
                          icon: const Icon(Icons.chevron_right),
                        ),
                        Text(
                          'صفحة $_page من $pages',
                          style: const TextStyle(color: AppColors.muted),
                        ),
                        IconButton(
                          onPressed: _page < pages
                              ? () {
                                  setState(() => _page += 1);
                                  _fetch();
                                }
                              : null,
                          icon: const Icon(Icons.chevron_left),
                        ),
                      ],
                    ),
                  ],
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _ActionFilter extends StatelessWidget {
  const _ActionFilter({required this.value, required this.onChanged});
  final String value;
  final ValueChanged<String> onChanged;

  @override
  Widget build(BuildContext context) {
    const options = [
      ('', 'الكل'),
      ('BUY', 'شراء'),
      ('SELL', 'بيع'),
      ('HOLD', 'انتظار'),
    ];
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        for (final o in options)
          Padding(
            padding: const EdgeInsets.only(left: 6),
            child: ChoiceChip(
              label: Text(o.$2),
              selected: value == o.$1,
              onSelected: (_) => onChanged(o.$1),
              showCheckmark: false,
              labelStyle: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w700,
                color: value == o.$1
                    ? actionColor(o.$1.isEmpty ? null : o.$1)
                    : AppColors.muted,
              ),
              selectedColor: actionSoftColor(o.$1.isEmpty ? null : o.$1),
              backgroundColor: AppColors.surfaceAlt,
              side: BorderSide(
                color: value == o.$1
                    ? actionColor(
                        o.$1.isEmpty ? null : o.$1,
                      ).withValues(alpha: 0.5)
                    : AppColors.border,
              ),
            ),
          ),
      ],
    );
  }
}

class _MenuFilter extends StatelessWidget {
  const _MenuFilter({
    required this.label,
    required this.options,
    required this.value,
    required this.onChanged,
  });
  final String label;
  final List<(String, String)> options;
  final String value;
  final ValueChanged<String> onChanged;

  @override
  Widget build(BuildContext context) {
    return PopupMenuButton<String>(
      onSelected: onChanged,
      color: AppColors.surfaceAlt,
      position: PopupMenuPosition.under,
      itemBuilder: (context) => [
        for (final o in options)
          PopupMenuItem(
            value: o.$1,
            child: Text(
              o.$2,
              style: TextStyle(
                color: o.$1 == value ? AppColors.green : AppColors.text,
                fontSize: 13,
              ),
            ),
          ),
      ],
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        decoration: BoxDecoration(
          color: AppColors.surfaceAlt,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: AppColors.border),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              label,
              style: const TextStyle(fontSize: 12.5, color: AppColors.text),
            ),
            const SizedBox(width: 6),
            const Icon(Icons.expand_more, size: 16, color: AppColors.muted),
          ],
        ),
      ),
    );
  }
}
