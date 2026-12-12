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

/// Early-opportunity research page (Phase 2.3).
///
/// The screen ranks rule-based research scores only. Every visible label makes
/// clear that these are not probabilities of an up move and not trade calls.
class OpportunitiesPage extends StatefulWidget {
  const OpportunitiesPage({super.key});

  @override
  State<OpportunitiesPage> createState() => _OpportunitiesPageState();
}

class _OpportunitiesPageState extends State<OpportunitiesPage> {
  int _horizon = 5;
  bool _loading = true;
  String? _error;
  Map<String, dynamic>? _data;
  Map<String, dynamic>? _forward;
  String? _forwardError;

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
      _forwardError = null;
    });
    final horizon = _horizon;
    final forwardFuture = _api
        .opportunityForwardReport(horizon: horizon)
        .then<Map<String, dynamic>?>((v) => v)
        .catchError((e) {
      if (mounted && _horizon == horizon) {
        _forwardError = e.toString();
      }
      return null;
    });
    try {
      final data = await _api.opportunities(horizon: horizon, limit: 60);
      final forward = await forwardFuture;
      if (!mounted || _horizon != horizon) return;
      setState(() {
        _data = data;
        _forward = forward;
        _loading = false;
      });
    } catch (e) {
      await forwardFuture;
      if (!mounted || _horizon != horizon) return;
      setState(() {
        _error = e.toString();
        _loading = false;
      });
    }
  }

  void _selectHorizon(int horizon) {
    if (horizon == _horizon) return;
    setState(() => _horizon = horizon);
    _fetch();
  }

  @override
  Widget build(BuildContext context) {
    final data = _data;
    final items = (data?['items'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final counts = (data?['counts'] as Map?)?.cast<String, dynamic>();
    final noOpportunity = data?['no_opportunity'] == true;

    return SmoothScrollView(
      storageKey: 'opportunities',
      padding: const EdgeInsets.fromLTRB(20, 24, 20, 40),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 1180),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              PageHeader(
                title: 'الفرص المبكرة',
                subtitle: 'مؤشرات بحثية مبكرة قبل الحركة السعرية الكبيرة — على أحدث جلسة نهائية فقط.',
                actions: [
                  NavIconButton(
                    icon: Icons.refresh,
                    tooltip: 'تحديث الفرص',
                    onPressed: _loading ? null : _fetch,
                  ),
                ],
              ),
              const DemoBanner(compact: true),
              const SizedBox(height: 14),
              _HorizonSelector(selected: _horizon, onSelect: _selectHorizon),
              const SizedBox(height: 14),
              if (_loading && data == null)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 60),
                  child: LoadingView(label: 'جارٍ تقييم فرص أحدث جلسة نهائية...'),
                )
              else if (_error != null)
                ErrorView(message: _error!, onRetry: _fetch)
              else if (data == null || data['available'] != true)
                AppCard(
                  child: Column(
                    children: [
                      const Icon(Icons.info_outline, color: AppColors.muted, size: 40),
                      const SizedBox(height: 10),
                      Text(
                        data?['reason_ar']?.toString() ?? 'لا تتوفر بيانات كافية لهذا الأفق.',
                        textAlign: TextAlign.center,
                        style: const TextStyle(color: AppColors.text, fontSize: 14.5),
                      ),
                    ],
                  ),
                )
              else ...[
                _Disclaimer(text: data['disclaimer_ar']?.toString() ?? ''),
                const SizedBox(height: 14),
                _SessionBar(data: data),
                const SizedBox(height: 14),
                _SummaryStrip(counts: counts ?? const {}, data: data),
                const SizedBox(height: 14),
                if (noOpportunity)
                  _NoOpportunity(data: data)
                else ...[
                  Row(
                    children: [
                      const Expanded(
                        child: SectionHeader(
                          title: 'الترتيب البحثي',
                          subtitle: 'مسجل ترتيبه ابجديًا عند تساوي الدرجة — الترتيب ليس توصية.',
                        ),
                      ),
                      if (items.length < ((counts?['listed'] as num?)?.toInt() ?? items.length))
                        Text(
                          'عرض ${items.length} من ${counts?['listed']}',
                          style: const TextStyle(color: AppColors.muted, fontSize: 12),
                        ),
                    ],
                  ),
                  for (var i = 0; i < items.length; i++)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 12),
                      child: _OpportunityCard(item: items[i], rank: i + 1),
                    ),
                ],
                const SizedBox(height: 10),
                _ExclusionCard(data: data),
                const SizedBox(height: 14),
                _MethodologyCard(data: data),
                const SizedBox(height: 18),
                _ForwardEvaluationSection(
                  horizon: _horizon,
                  report: _forward,
                  error: _forwardError,
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

class _HorizonSelector extends StatelessWidget {
  const _HorizonSelector({required this.selected, required this.onSelect});
  final int selected;
  final ValueChanged<int> onSelect;

  static const _options = [
    (value: 5, label: 'أفق 5 جلسات'),
    (value: 10, label: 'أفق 10 جلسات'),
    (value: 20, label: 'أفق 20 جلسة'),
  ];

  @override
  Widget build(BuildContext context) {
    return Wrap(
      spacing: 8,
      children: _options.map((o) {
        final active = o.value == selected;
        return ChoiceChip(
          label: Text(o.label),
          selected: active,
          onSelected: (_) => onSelect(o.value),
          labelStyle: TextStyle(
            color: active ? AppColors.green : AppColors.muted,
            fontWeight: FontWeight.w700,
            fontSize: 13,
          ),
          selectedColor: AppColors.greenSoft,
          backgroundColor: AppColors.surfaceAlt,
          side: BorderSide(color: active ? AppColors.green.withValues(alpha: 0.6) : AppColors.border),
          showCheckmark: false,
        );
      }).toList(),
    );
  }
}

class _Disclaimer extends StatelessWidget {
  const _Disclaimer({required this.text});
  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
      decoration: BoxDecoration(
        color: AppColors.amberSoft,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AppColors.amber.withValues(alpha: 0.35)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Icon(Icons.science_outlined, color: AppColors.amber, size: 18),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              text,
              style: const TextStyle(color: AppColors.amber, fontSize: 12.5, height: 1.6),
            ),
          ),
        ],
      ),
    );
  }
}

class _SessionBar extends StatelessWidget {
  const _SessionBar({required this.data});
  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final calendar = data['calendar_status']?.toString() ?? 'UNKNOWN';
    final official = calendar == 'OFFICIAL_SESSION';
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        _Pill(
          icon: Icons.event_available_outlined,
          label: 'الجلسة المرجعية: ${dateLabel(data['session_date']?.toString())}',
          color: AppColors.blue,
        ),
        _Pill(
          icon: official ? Icons.verified_outlined : Icons.help_outline,
          label: official ? 'تقويم: جلسة رسمية' : 'تقويم: غير مصنف رسميًا',
          color: official ? AppColors.green : AppColors.amber,
        ),
        _Pill(
          icon: Icons.rule_outlined,
          label: 'إصدار الاستراتيجية ${data['strategy_version']} — التقييم ${data['scoring_version']}',
          color: AppColors.muted,
        ),
      ],
    );
  }
}

class _SummaryStrip extends StatelessWidget {
  const _SummaryStrip({required this.counts, required this.data});
  final Map<String, dynamic> counts;
  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final evaluated = (counts['evaluated'] as num?)?.toInt() ?? 0;
    final eligible = (counts['eligible'] as num?)?.toInt() ?? 0;
    final listed = (counts['listed'] as num?)?.toInt() ?? 0;
    final excluded = (counts['excluded'] as num?)?.toInt() ?? 0;
    return ResponsiveWrap(
      minWidth: 150,
      children: [
        _Stat(label: 'أسهم جرى تقييمها', value: '$evaluated', color: AppColors.blue),
        _Stat(label: 'اجتازت شروط الأهلية', value: '$eligible', color: AppColors.green),
        _Stat(label: 'بلغت حد الدرجة للعرض', value: '$listed', color: AppColors.green),
        _Stat(label: 'مستبعدة لأسباب بيانات', value: '$excluded', color: AppColors.amber),
        _Stat(
          label: 'حد العرض لهذا الأفق',
          value: score(data['min_list_score'] as num?),
          color: AppColors.muted,
        ),
      ],
    );
  }
}

class _Stat extends StatelessWidget {
  const _Stat({required this.label, required this.value, required this.color});
  final String label;
  final String value;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return AppCard(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(label, style: const TextStyle(color: AppColors.muted, fontSize: 11.5), maxLines: 2),
          const SizedBox(height: 4),
          Text(value, style: TextStyle(color: color, fontSize: 22, fontWeight: FontWeight.w700)),
        ],
      ),
    );
  }
}

class _NoOpportunity extends StatelessWidget {
  const _NoOpportunity({required this.data});
  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    return AppCard(
      color: AppColors.surfaceAlt,
      padding: const EdgeInsets.all(22),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(color: AppColors.amberSoft, borderRadius: BorderRadius.circular(12)),
                child: const Icon(Icons.search_off, color: AppColors.amber, size: 22),
              ),
              const SizedBox(width: 12),
              const Expanded(
                child: Text(
                  'NO OPPORTUNITY — لا توجد فرص مؤهلة الآن',
                  style: TextStyle(color: AppColors.text, fontSize: 17, fontWeight: FontWeight.w700),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          Text(
            data['no_opportunity_reason_ar']?.toString() ??
                'لم يستوفِ أي سهم شروط الأهلية والدرجة لهذا الأفق.',
            style: const TextStyle(color: AppColors.muted, fontSize: 13.5, height: 1.6),
          ),
          const SizedBox(height: 10),
          const Text(
            'غياب الفرص يعني أن الشروط البحثية لم تتحقق، وليس تنبؤًا بهبوط السوق.',
            style: TextStyle(color: AppColors.muted, fontSize: 12.5, height: 1.6),
          ),
        ],
      ),
    );
  }
}

class _OpportunityCard extends StatelessWidget {
  const _OpportunityCard({required this.item, required this.rank});
  final Map<String, dynamic> item;
  final int rank;

  @override
  Widget build(BuildContext context) {
    final scores = (item['scores'] as Map?)?.cast<String, dynamic>() ?? const {};
    final opportunity = (scores['opportunity'] as num?)?.toDouble();
    final strength = item['signal_strength']?.toString() ?? 'NONE';
    final quality = item['data_quality_status']?.toString() ?? '';
    final contributing = (item['contributing_factors'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final warnings = (item['warning_factors'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final invalidation = (item['invalidation_conditions'] as List?)?.cast<Map<String, dynamic>>() ?? const [];

    return AppCard(
      onTap: () => Navigator.of(context).push(
        MaterialPageRoute(builder: (_) => StockDetailPage(symbol: item['symbol'].toString())),
      ),
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _RankBadge(rank: rank),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Text(
                          item['symbol']?.toString() ?? '',
                          textDirection: TextDirection.ltr,
                          style: const TextStyle(color: AppColors.text, fontSize: 17, fontWeight: FontWeight.w700),
                        ),
                        const SizedBox(width: 8),
                        _Pill(
                          icon: quality == 'OK' ? Icons.check_circle_outline : Icons.error_outline,
                          label: quality == 'OK' ? 'جودة جيدة' : 'جودة منخفضة',
                          color: quality == 'OK' ? AppColors.green : AppColors.amber,
                          compact: true,
                        ),
                      ],
                    ),
                    const SizedBox(height: 3),
                    Text(
                      '${item['name_ar'] ?? ''} • ${item['sector_ar'] ?? ''}',
                      style: const TextStyle(color: AppColors.muted, fontSize: 12.5),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 10),
              Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(
                    score(opportunity),
                    style: TextStyle(color: _strengthColor(strength), fontSize: 28, fontWeight: FontWeight.w700),
                  ),
                  _Pill(
                    icon: Icons.bolt,
                    label: _strengthLabel(strength),
                    color: _strengthColor(strength),
                    compact: true,
                  ),
                ],
              ),
            ],
          ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 10,
            runSpacing: 8,
            children: [
              _SubScore(label: 'الزخم', value: (scores['momentum'] as num?)?.toDouble()),
              _SubScore(label: 'الحجم', value: (scores['volume'] as num?)?.toDouble()),
              _SubScore(label: 'الاتجاه', value: (scores['trend'] as num?)?.toDouble()),
              _SubScore(label: 'السيولة', value: (scores['liquidity'] as num?)?.toDouble()),
              _SubScore(label: 'الأمان', value: (scores['risk'] as num?)?.toDouble()),
            ],
          ),
          const SizedBox(height: 6),
          Theme(
            data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
            child: ExpansionTile(
              tilePadding: EdgeInsets.zero,
              childrenPadding: const EdgeInsets.only(bottom: 4),
              iconColor: AppColors.muted,
              collapsedIconColor: AppColors.muted,
              title: const Text(
                'الأسباب والتحذيرات وشروط الإبطال',
                style: TextStyle(color: AppColors.muted, fontSize: 12.5, fontWeight: FontWeight.w600),
              ),
              children: [
                _FactorGroup(
                  title: 'عوامل داعمة',
                  icon: Icons.trending_up,
                  color: AppColors.green,
                  lines: contributing
                      .take(6)
                      .map((f) => f['label_ar']?.toString() ?? '')
                      .where((s) => s.isNotEmpty)
                      .toList(),
                ),
                _FactorGroup(
                  title: 'عوامل تحذيرية',
                  icon: Icons.warning_amber_rounded,
                  color: AppColors.amber,
                  lines: warnings
                      .take(8)
                      .map((f) => f['detail_ar']?.toString() ?? f['label_ar']?.toString() ?? '')
                      .where((s) => s.isNotEmpty)
                      .toList(),
                ),
                _FactorGroup(
                  title: 'شروط إبطال السيناريو',
                  icon: Icons.shield_outlined,
                  color: AppColors.red,
                  lines: invalidation
                      .map((f) => f['detail_ar']?.toString() ?? '')
                      .where((s) => s.isNotEmpty)
                      .toList(),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _RankBadge extends StatelessWidget {
  const _RankBadge({required this.rank});
  final int rank;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 30,
      height: 30,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        color: AppColors.surfaceAlt,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppColors.border),
      ),
      child: Text(
        '$rank',
        textDirection: TextDirection.ltr,
        style: const TextStyle(color: AppColors.muted, fontSize: 12.5, fontWeight: FontWeight.w700),
      ),
    );
  }
}

class _SubScore extends StatelessWidget {
  const _SubScore({required this.label, required this.value});
  final String label;
  final double? value;

  @override
  Widget build(BuildContext context) {
    final color = value == null
        ? AppColors.muted
        : value! >= 60
            ? AppColors.green
            : value! >= 45
                ? AppColors.amber
                : AppColors.red;
    return SizedBox(
      width: 104,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(label, style: const TextStyle(color: AppColors.muted, fontSize: 11.5)),
              ),
              Text(score(value), style: TextStyle(color: color, fontSize: 11.5, fontWeight: FontWeight.w700)),
            ],
          ),
          const SizedBox(height: 4),
          ScoreBar(score: value, action: 'BUY'),
        ],
      ),
    );
  }
}

class _FactorGroup extends StatelessWidget {
  const _FactorGroup({required this.title, required this.icon, required this.color, required this.lines});
  final String title;
  final IconData icon;
  final Color color;
  final List<String> lines;

  @override
  Widget build(BuildContext context) {
    if (lines.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(icon, size: 15, color: color),
              const SizedBox(width: 6),
              Text(title, style: TextStyle(color: color, fontSize: 12.5, fontWeight: FontWeight.w700)),
            ],
          ),
          const SizedBox(height: 5),
          for (final line in lines)
            Padding(
              padding: const EdgeInsets.only(bottom: 3),
              child: Text(
                '• $line',
                style: const TextStyle(color: AppColors.muted, fontSize: 12.5, height: 1.55),
              ),
            ),
        ],
      ),
    );
  }
}

class _ExclusionCard extends StatelessWidget {
  const _ExclusionCard({required this.data});
  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final counts = (data['counts'] as Map?)?.cast<String, dynamic>() ?? const {};
    final reasons = (counts['excluded_by_reason'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final below = (counts['eligible_below_min_score'] as num?)?.toInt() ?? 0;
    if (reasons.isEmpty && below == 0) return const SizedBox.shrink();
    return AppCard(
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const SectionHeader(
            title: 'لماذا استُبعدت أسهم أخرى؟',
            subtitle: 'الاستبعاد قرار بيانات، وليس تقييمًا سلبيًا للسهم.',
          ),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final r in reasons)
                _Pill(
                  icon: Icons.block,
                  label: '${r['reason_ar'] ?? r['code']} (${r['count']})',
                  color: AppColors.amber,
                  compact: true,
                ),
              if (below > 0)
                _Pill(
                  icon: Icons.speed,
                  label: 'بلغت الأهلية دون حد الدرجة ($below)',
                  color: AppColors.muted,
                  compact: true,
                ),
            ],
          ),
        ],
      ),
    );
  }
}

class _MethodologyCard extends StatelessWidget {
  const _MethodologyCard({required this.data});
  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final weights = (data['weights'] as Map?)?.cast<String, dynamic>() ?? const {};
    final labels = {
      'momentum': 'الزخم',
      'volume': 'الحجم',
      'trend': 'الاتجاه',
      'liquidity': 'السيولة',
      'risk': 'الأمان',
    };
    return AppCard(
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const SectionHeader(
            title: 'كيف تُحسب الدرجة؟',
            subtitle: 'أوزان ثابتة بإصدار موثق — لم تُعاير على نتائج تاريخية ولم تُعرض كدليل نجاح.',
          ),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final entry in labels.entries)
                if (weights[entry.key] != null)
                  _Pill(
                    icon: Icons.balance,
                    label: '${entry.value} ${weights[entry.key]}%',
                    color: AppColors.blue,
                    compact: true,
                  ),
            ],
          ),
          const SizedBox(height: 10),
          const Text(
            'درجة الفرصة مقياس بحثي من 0 إلى 100 يجمع خمس درجات فرعية. لا تمثل احتمال صعود، '
            'ولا توقع عائدًا، ولا تُعد أمرًا بتداول. الأهلية منفصلة عن الدرجة: قد تُستبعد فرصة '
            'مرتفعة الدرجة بسبب قدم البيانات أو ضعف السيولة أو شموع مشتبهة.',
            style: TextStyle(color: AppColors.muted, fontSize: 12.5, height: 1.65),
          ),
        ],
      ),
    );
  }
}

class _Pill extends StatelessWidget {
  const _Pill({required this.icon, required this.label, required this.color, this.compact = false});
  final IconData icon;
  final String label;
  final Color color;
  final bool compact;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: EdgeInsets.symmetric(horizontal: compact ? 8 : 12, vertical: compact ? 4 : 6),
      decoration: BoxDecoration(
        color: AppColors.surfaceAlt,
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: color.withValues(alpha: 0.35)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: compact ? 13 : 15, color: color),
          const SizedBox(width: 5),
          Flexible(
            child: Text(
              label,
              style: TextStyle(color: color, fontSize: compact ? 11 : 12, fontWeight: FontWeight.w600),
            ),
          ),
        ],
      ),
    );
  }
}

Color _strengthColor(String strength) {
  switch (strength) {
    case 'STRONG':
      return AppColors.green;
    case 'MODERATE':
      return AppColors.blue;
    case 'WEAK':
      return AppColors.amber;
    default:
      return AppColors.muted;
  }
}

String _strengthLabel(String strength) {
  switch (strength) {
    case 'STRONG':
      return 'قوة بحثية عالية';
    case 'MODERATE':
      return 'قوة بحثية متوسطة';
    case 'WEAK':
      return 'قوة بحثية منخفضة';
    default:
      return 'غير مصنفة';
  }
}

class _ForwardEvaluationSection extends StatelessWidget {
  const _ForwardEvaluationSection({
    required this.horizon,
    required this.report,
    required this.error,
  });

  final int horizon;
  final Map<String, dynamic>? report;
  final String? error;

  @override
  Widget build(BuildContext context) {
    if (error != null) {
      return AppCard(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const SectionHeader(
              title: 'التقييم المستقبلي الاستباقي (بحثي)',
              subtitle: 'تعذّر تحميل تقرير التقييم المستقبلي لهذه الجلسة.',
            ),
            Text(error!, style: const TextStyle(color: AppColors.red, fontSize: 12.5)),
          ],
        ),
      );
    }
    final r = report;
    if (r == null) return const SizedBox.shrink();

    final counts = (r['counts'] as Map?)?.cast<String, dynamic>() ?? const {};
    final tracked = (counts['tracked'] as num?)?.toInt() ?? 0;
    final completed = (counts['completed'] as num?)?.toInt() ?? 0;
    final pending = (counts['pending'] as num?)?.toInt() ?? 0;
    final invalid = (counts['invalid'] as num?)?.toInt() ?? 0;
    final topGroups = (r['top_groups'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final comparisons = (r['comparisons'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final buckets = (r['buckets'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final correlation = (r['correlation'] as Map?)?.cast<String, dynamic>() ?? const {};
    final mae = (r['mae'] as Map?)?.cast<String, dynamic>() ?? const {};
    final quality = (r['quality'] as Map?)?.cast<String, dynamic>() ?? const {};
    final benchmark = (r['benchmark'] as Map?)?.cast<String, dynamic>() ?? const {};
    final historical = (r['historical_exploratory'] as Map?)?.cast<String, dynamic>() ?? const {};
    final invalidReasons = (quality['invalid_reasons'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final mode = r['mode']?.toString() ?? 'PROSPECTIVE';
    final horizonLabel = r['horizon_label_ar']?.toString() ?? 'أفق $horizon جلسات';
    final latestEval = r['latest_evaluation_date']?.toString();

    return AppCard(
      padding: const EdgeInsets.all(18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const SectionHeader(
            title: 'التقييم المستقبلي الاستباقي (بحثي)',
            subtitle: 'قياس وصفي للعوائد الفعلية بعد حفظ الدرجات — منفصل تمامًا عن التنبؤ أو الاحتمالات.',
          ),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              _Pill(
                icon: Icons.track_changes_outlined,
                label: 'الوضع: $mode (استباقي)',
                color: AppColors.blue,
                compact: true,
              ),
              _Pill(
                icon: Icons.schedule_outlined,
                label: horizonLabel,
                color: AppColors.green,
                compact: true,
              ),
              if (latestEval != null)
                _Pill(
                  icon: Icons.event_outlined,
                  label: 'آخر تقييم مرصود: ${dateLabel(latestEval)}',
                  color: AppColors.muted,
                  compact: true,
                ),
              _Pill(
                icon: Icons.rule_outlined,
                label: 'الاستراتيجية ${r['strategy_version'] ?? 'v1'}',
                color: AppColors.muted,
                compact: true,
              ),
            ],
          ),
          const SizedBox(height: 12),
          _Disclaimer(text: r['disclaimer_ar']?.toString() ?? ''),
          const SizedBox(height: 14),
          ResponsiveWrap(
            minWidth: 140,
            children: [
              _Stat(label: 'مرصود ($horizonLabel)', value: '$tracked', color: AppColors.blue),
              _Stat(label: 'نتائج مكتملة', value: '$completed', color: AppColors.green),
              _Stat(label: 'قيد الانتظار', value: '$pending', color: AppColors.amber),
              _Stat(label: 'غير صالح (بيانات)', value: '$invalid', color: AppColors.red),
            ],
          ),
          const SizedBox(height: 14),
          if (completed == 0)
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: AppColors.surfaceAlt,
                borderRadius: BorderRadius.circular(14),
                border: Border.all(color: AppColors.border),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Row(
                    children: [
                      Icon(Icons.hourglass_empty, color: AppColors.amber, size: 20),
                      SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          'لا توجد نتائج مكتملة لهذا الأفق بعد',
                          style: TextStyle(color: AppColors.text, fontSize: 15, fontWeight: FontWeight.w700),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  Text(
                    tracked == 0
                        ? 'لم تُنشأ صفوف تتبع مستقبلية لهذا الأفق بعد.'
                        : 'يوجد $pending سجلًا قيد الانتظار؛ لا تُحسب أي نتيجة قبل اكتمال $horizon جلسات FINAL فعلية بعد تاريخ التقييم، ولا تُختلق نتائج تاريخية بأثر رجعي.',
                    style: const TextStyle(color: AppColors.muted, fontSize: 13, height: 1.6),
                  ),
                ],
              ),
            )
          else ...[
            if (topGroups.isNotEmpty) ...[
              const Text(
                'أداء المجموعات الأعلى ترتيبًا',
                style: TextStyle(color: AppColors.text, fontSize: 14.5, fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 8),
              ResponsiveWrap(
                minWidth: 210,
                children: [
                  for (final g in topGroups) _ForwardMetricCard(group: g),
                ],
              ),
              const SizedBox(height: 14),
            ],
            if (comparisons.isNotEmpty) ...[
              const Text(
                'مقارنة المجموعات المؤهلة',
                style: TextStyle(color: AppColors.text, fontSize: 14.5, fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 8),
              ResponsiveWrap(
                minWidth: 240,
                children: [
                  for (final g in comparisons) _ForwardMetricCard(group: g),
                ],
              ),
              const SizedBox(height: 14),
            ],
            if (buckets.isNotEmpty) ...[
              const Text(
                'توزيع النتائج حسب شرائح الدرجات',
                style: TextStyle(color: AppColors.text, fontSize: 14.5, fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 8),
              Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: AppColors.surfaceAlt,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: AppColors.border),
                ),
                child: Column(
                  children: [
                    for (var i = 0; i < buckets.length; i++) ...[
                      if (i > 0) const Divider(height: 14, color: AppColors.border),
                      _BucketRow(bucket: buckets[i]),
                    ],
                  ],
                ),
              ),
              const SizedBox(height: 14),
            ],
            if ((mae['sample_size'] as num?)?.toInt() != null && (mae['sample_size'] as num).toInt() > 0) ...[
              Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: AppColors.surfaceAlt,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: AppColors.border),
                ),
                child: Wrap(
                  spacing: 16,
                  runSpacing: 6,
                  children: [
                    Text(
                      'أقصى تراجع ضمن النافذة (MAE) — عينة ${mae['sample_size']}:',
                      style: const TextStyle(color: AppColors.muted, fontSize: 12.5, fontWeight: FontWeight.w600),
                    ),
                    Text(
                      'المتوسط ${pct(mae['average_pct'] as num?)}',
                      style: const TextStyle(color: AppColors.red, fontSize: 12.5, fontWeight: FontWeight.w700),
                    ),
                    Text(
                      'الوسيط ${pct(mae['median_pct'] as num?)}',
                      style: const TextStyle(color: AppColors.text, fontSize: 12.5, fontWeight: FontWeight.w700),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 14),
            ],
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: AppColors.surfaceAlt,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: AppColors.border),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Icon(
                        correlation['available'] == true ? Icons.analytics_outlined : Icons.info_outline,
                        size: 16,
                        color: correlation['available'] == true ? AppColors.blue : AppColors.amber,
                      ),
                      const SizedBox(width: 6),
                      const Text(
                        'ارتباط الرتب (Spearman)',
                        style: TextStyle(color: AppColors.text, fontSize: 13, fontWeight: FontWeight.w700),
                      ),
                    ],
                  ),
                  const SizedBox(height: 6),
                  if (correlation['available'] == true) ...[
                    Text(
                      'معامل الارتباط: ${(correlation['rho'] as num?)?.toStringAsFixed(4) ?? '—'} (عينة ${correlation['sample_size']})',
                      style: const TextStyle(color: AppColors.blue, fontSize: 13, fontWeight: FontWeight.w700),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      correlation['interpretation_ar']?.toString() ?? '',
                      style: const TextStyle(color: AppColors.muted, fontSize: 12, height: 1.5),
                    ),
                  ] else
                    Text(
                      correlation['reason_ar']?.toString() ?? 'العينة دون الحد الأدنى المطلوب لحساب الارتباط.',
                      style: const TextStyle(color: AppColors.muted, fontSize: 12.5, height: 1.5),
                    ),
                ],
              ),
            ),
          ],
          const SizedBox(height: 14),
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: AppColors.surfaceAlt,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: AppColors.border),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'تحذيرات جودة البيانات والقيود المعلنة',
                  style: TextStyle(color: AppColors.amber, fontSize: 12.5, fontWeight: FontWeight.w700),
                ),
                const SizedBox(height: 6),
                for (final note in [
                  quality['adjusted_price_note_ar']?.toString(),
                  quality['observed_sessions_note_ar']?.toString(),
                  quality['sample_note_ar']?.toString(),
                  benchmark['reason_ar']?.toString(),
                  historical['reason_ar']?.toString(),
                ])
                  if (note != null && note.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 4),
                      child: Text(
                        '• $note',
                        style: const TextStyle(color: AppColors.muted, fontSize: 12, height: 1.5),
                      ),
                    ),
                if (invalidReasons.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  for (final ir in invalidReasons)
                    Text(
                      '• سجل غير صالح (${ir['count']}): ${ir['reason_ar']}',
                      style: const TextStyle(color: AppColors.red, fontSize: 12, height: 1.5),
                    ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _ForwardMetricCard extends StatelessWidget {
  const _ForwardMetricCard({required this.group});
  final Map<String, dynamic> group;

  @override
  Widget build(BuildContext context) {
    final sample = (group['sample_size'] as num?)?.toInt() ?? 0;
    final avg = group['average_pct'] as num?;
    final med = group['median_pct'] as num?;
    final pos = group['positive_rate_pct'] as num?;
    final lowSample = group['low_sample'] == true;
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppColors.surfaceAlt,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  group['label_ar']?.toString() ?? '',
                  style: const TextStyle(color: AppColors.text, fontSize: 13, fontWeight: FontWeight.w700),
                ),
              ),
              Text(
                'عينة: $sample',
                style: TextStyle(color: lowSample ? AppColors.amber : AppColors.muted, fontSize: 11.5),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            sample == 0
                ? 'لا توجد عينات مكتملة'
                : 'المتوسط: ${pct(avg)}  •  الوسيط: ${pct(med)}  •  موجب: ${pos == null ? '—' : '${pos.toStringAsFixed(1)}%'}',
            style: const TextStyle(color: AppColors.muted, fontSize: 12, height: 1.5),
          ),
        ],
      ),
    );
  }
}

class _BucketRow extends StatelessWidget {
  const _BucketRow({required this.bucket});
  final Map<String, dynamic> bucket;

  @override
  Widget build(BuildContext context) {
    final sample = (bucket['sample_size'] as num?)?.toInt() ?? 0;
    final avg = bucket['average_pct'] as num?;
    final med = bucket['median_pct'] as num?;
    final pos = bucket['positive_rate_pct'] as num?;
    return Row(
      children: [
        SizedBox(
          width: 78,
          child: Text(
            bucket['label']?.toString() ?? '',
            textDirection: TextDirection.ltr,
            style: const TextStyle(color: AppColors.text, fontSize: 12.5, fontWeight: FontWeight.w700),
          ),
        ),
        const SizedBox(width: 8),
        Expanded(
          child: Text(
            sample == 0
                ? '0 عينات'
                : '$sample عينة • متوسط ${pct(avg)} • وسيط ${pct(med)} • موجب ${pos == null ? '—' : '${pos.toStringAsFixed(1)}%'}',
            style: const TextStyle(color: AppColors.muted, fontSize: 12),
          ),
        ),
      ],
    );
  }
}
