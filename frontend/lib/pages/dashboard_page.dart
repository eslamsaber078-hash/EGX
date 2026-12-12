import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/format.dart';
import '../core/smooth_scroll.dart';
import '../core/theme.dart';
import '../state/app_state.dart';
import '../widgets/common.dart';
import '../widgets/page_header.dart';
import '../widgets/signal_widgets.dart';
import 'stock_detail_page.dart';

class DashboardPage extends StatelessWidget {
  const DashboardPage({
    super.key,
    required this.onOpenScreener,
    required this.onOpenAlerts,
  });
  final VoidCallback onOpenScreener;
  final VoidCallback onOpenAlerts;

  @override
  Widget build(BuildContext context) {
    final state = context.watch<AppState>();
    if (state.dashboard == null) {
      if (state.loading) return const LoadingView();
      return ErrorView(
        message: state.error ?? 'تعذر تحميل لوحة المتابعة',
        onRetry: state.init,
      );
    }
    final d = state.dashboard!;
    final best =
        (d['best_opportunities'] as List?)?.cast<Map<String, dynamic>>() ??
        const [];
    final recent =
        (d['recent_signals'] as List?)?.cast<Map<String, dynamic>>() ??
        const [];
    final indices =
        (d['indices'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final counts = (d['counts'] as Map?)?.cast<String, dynamic>() ?? const {};
    final market = (d['market'] as Map?)?.cast<String, dynamic>() ?? const {};
    final movers = (d['movers'] as Map?)?.cast<String, dynamic>() ?? const {};
    final watchlist =
        (d['watchlist'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final meta = d['meta'] as Map? ?? const {};
    final verification = (state.meta?['verification'] as Map?)
        ?.cast<String, dynamic>();
    final verificationNote = state.demoMode
        ? ''
        : verification?['available'] == true
        ? ' · تحقق مستقل: ${verification!['verified'] ?? 0}/${verification['total'] ?? 0} سهم مطابق'
        : ' · التحقق المستقل غير متاح الآن';

    return RefreshIndicator(
      onRefresh: state.reload,
      color: AppColors.green,
      child: SmoothScrollView(
        storageKey: 'dashboard',
        physics: const AlwaysScrollableScrollPhysics(
          parent: ClampingScrollPhysics(),
        ),
        padding: const EdgeInsets.fromLTRB(20, 24, 20, 40),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 1280),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                PageHeader(
                  title: 'لوحة المتابعة',
                  subtitle:
                      'آخر تحديث للبيانات: ${timeAgo(meta['last_update'] as String?).isEmpty ? 'لم يتم بعد' : timeAgo(meta['last_update'] as String?)}$verificationNote',
                  actions: MediaQuery.sizeOf(context).width >= 1000
                      ? [
                          if (state.demoMode) _DemoTag(),
                          NavIconButton(
                            icon: state.refreshing
                                ? Icons.hourglass_top
                                : Icons.refresh,
                            tooltip: 'تحديث السوق الآن',
                            onPressed: state.refreshing
                                ? null
                                : () async {
                                    try {
                                      await state.refreshMarket();
                                      if (context.mounted) {
                                        ScaffoldMessenger.of(
                                          context,
                                        ).showSnackBar(
                                          const SnackBar(
                                            content: Text(
                                              'تم تحديث البيانات وإعادة حساب الإشارات.',
                                            ),
                                          ),
                                        );
                                      }
                                    } catch (e) {
                                      if (context.mounted) {
                                        ScaffoldMessenger.of(
                                          context,
                                        ).showSnackBar(
                                          SnackBar(
                                            content: Text('تعذر التحديث: $e'),
                                          ),
                                        );
                                      }
                                    }
                                  },
                          ),
                          NavIconButton(
                            icon: Icons.notifications_outlined,
                            badge: state.unread,
                            tooltip: 'التنبيهات',
                            onPressed: onOpenAlerts,
                          ),
                        ]
                      : const [],
                ),
                const DemoBanner(compact: false),
                const SizedBox(height: 18),
                if (best.isNotEmpty)
                  _HeroOpportunity(
                    item: best.first,
                    onDetails: () =>
                        _open(context, best.first['symbol'] as String),
                  ),
                const SizedBox(height: 16),
                ResponsiveWrap(
                  minWidth: 168,
                  children: [
                    MetricTile(
                      label: indices.isNotEmpty
                          ? '${indices[0]['symbol']}'
                          : 'EGX30',
                      value: indices.isNotEmpty
                          ? money((indices[0]['close'] as num?)?.toDouble())
                          : '—',
                      sub: indices.isNotEmpty
                          ? pct(indices[0]['change_pct'] as num?)
                          : 'غير متاح من المصدر',
                      icon: Icons.show_chart,
                      color:
                          (indices.isNotEmpty &&
                              (indices[0]['change_pct'] as num? ?? 0) < 0)
                          ? AppColors.red
                          : AppColors.green,
                    ),
                    if (indices.length > 1)
                      MetricTile(
                        label: '${indices[1]['symbol']}',
                        value: money((indices[1]['close'] as num?)?.toDouble()),
                        sub: pct(indices[1]['change_pct'] as num?),
                        icon: Icons.stacked_line_chart,
                        color: (indices[1]['change_pct'] as num? ?? 0) < 0
                            ? AppColors.red
                            : AppColors.green,
                      ),
                    MetricTile(
                      label: 'اتجاه السوق',
                      value: (market['direction_ar'] ?? '—').toString(),
                      sub:
                          '${market['advancers'] ?? 0} صاعد · ${market['decliners'] ?? 0} هابط',
                      icon: Icons.insights,
                      color:
                          ((market['decliners'] as num? ?? 0) >
                              (market['advancers'] as num? ?? 0))
                          ? AppColors.red
                          : AppColors.green,
                    ),
                    MetricTile(
                      label: 'فرص شراء',
                      value: '${counts['buy'] ?? 0}',
                      sub: 'من ${counts['monitored'] ?? 0} سهمًا مراقبًا',
                      icon: Icons.trending_up,
                      color: AppColors.green,
                    ),
                    MetricTile(
                      label: 'إشارات بيع',
                      value: '${counts['sell'] ?? 0}',
                      sub: 'تحتاج مراجعة مراكزك',
                      icon: Icons.trending_down,
                      color: AppColors.red,
                    ),
                    MetricTile(
                      label: 'انتظار',
                      value: '${counts['hold'] ?? 0}',
                      sub: (counts['expired'] as num? ?? 0) > 0
                          ? '${counts['expired']} توصية منتهية مستبعدة'
                          : 'لا توجد أفضلية واضحة',
                      icon: Icons.pause_circle_outline,
                      color: AppColors.amber,
                    ),
                  ],
                ),
                const SizedBox(height: 28),
                SectionHeader(
                  title: 'أفضل الفرص اليوم',
                  subtitle: 'مرتبة حسب درجة الاقتناع — الدرجة ليست احتمال ربح',
                  trailing: TextButton(
                    onPressed: onOpenScreener,
                    child: const Text(
                      'عرض كل الأسهم',
                      style: TextStyle(color: AppColors.green),
                    ),
                  ),
                ),
                if (best.isEmpty)
                  const AppCard(
                    child: EmptyState(
                      icon: Icons.search_off,
                      title: 'لا توجد فرص قوية اليوم',
                      subtitle: 'أفضل قرار الآن هو الانتظار ومراقبة السوق.',
                    ),
                  )
                else
                  Column(
                    children: [
                      for (final item in best.take(5))
                        Padding(
                          padding: const EdgeInsets.only(bottom: 10),
                          child: SignalTile(
                            item: item,
                            onTap: () =>
                                _open(context, item['symbol'] as String),
                          ),
                        ),
                    ],
                  ),
                const SizedBox(height: 24),
                LayoutBuilder(
                  builder: (context, c) {
                    final wide = c.maxWidth > 900;
                    final moversCard = _MoversCard(movers: movers);
                    final watchCard = _WatchlistCard(
                      items: watchlist,
                      onTap: (s) => _open(context, s),
                      onBrowse: onOpenScreener,
                    );
                    if (wide) {
                      return Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Expanded(child: moversCard),
                          const SizedBox(width: 14),
                          Expanded(child: watchCard),
                        ],
                      );
                    }
                    return Column(
                      children: [
                        moversCard,
                        const SizedBox(height: 14),
                        watchCard,
                      ],
                    );
                  },
                ),
                const SizedBox(height: 24),
                SectionHeader(
                  title: 'آخر الإشارات',
                  trailing: TextButton(
                    onPressed: onOpenScreener,
                    child: const Text(
                      'المزيد',
                      style: TextStyle(color: AppColors.green),
                    ),
                  ),
                ),
                if (recent.isEmpty)
                  const AppCard(
                    child: EmptyState(
                      icon: Icons.notifications_none,
                      title: 'لا توجد إشارات بعد',
                    ),
                  )
                else
                  Column(
                    children: [
                      for (final item in recent.take(6))
                        Padding(
                          padding: const EdgeInsets.only(bottom: 10),
                          child: SignalTile(
                            item: item,
                            dense: true,
                            onTap: () =>
                                _open(context, item['symbol'] as String),
                          ),
                        ),
                    ],
                  ),
                const SizedBox(height: 24),
                const _DataReadinessSection(),
                const SizedBox(height: 24),
                _Disclaimer(text: (meta['disclaimer_ar'] ?? '').toString()),
              ],
            ),
          ),
        ),
      ),
    );
  }

  void _open(BuildContext context, String symbol) {
    Navigator.of(
      context,
    ).push(MaterialPageRoute(builder: (_) => StockDetailPage(symbol: symbol)));
  }
}

class _DataReadinessSection extends StatelessWidget {
  const _DataReadinessSection();

  @override
  Widget build(BuildContext context) {
    final state = context.watch<AppState>();
    final meta = state.meta;
    return AppCard(
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'جاهزية بيانات السوق',
            style: TextStyle(
              fontSize: 16,
              fontWeight: FontWeight.w700,
              color: AppColors.text,
            ),
          ),
          const SizedBox(height: 12),
          _ReadinessItem(
            label: 'حالة المزود',
            value: _valueText(_providerStatus(state)),
          ),
          _ReadinessItem(
            label: 'حداثة البيانات',
            value: _valueText(_dataFreshness(meta)),
          ),
          _ReadinessItem(
            label: 'أساس التعديل',
            value: _valueText(_adjustmentBasis(meta)),
          ),
          _ReadinessItem(
            label: 'أساس الحجم',
            value: _valueText(_volumeBasis(meta)),
          ),
          _ReadinessItem(
            label: 'التحقق من التقويم',
            value: _valueText(_calendarVerification(state)),
          ),
          _ReadinessItem(
            label: 'تغطية إجراءات الشركات',
            value: _valueText(_corporateActionsCoverage(meta)),
          ),
          _ReadinessItem(
            label: 'تغطية المؤشرات',
            value: _valueText(_indexCoverage(state)),
          ),
          if (_hasDataWarnings(state)) ...[
            const SizedBox(height: 12),
            _buildWarnings(),
          ],
        ],
      ),
    );
  }

  static Widget _valueText(String text) {
    return Text(
      text,
      style: const TextStyle(
        fontSize: 12.5,
        fontWeight: FontWeight.w600,
        color: AppColors.text,
      ),
    );
  }

  String _providerStatus(AppState state) {
    if (state.demoMode) return 'وضع تجريبي (DEMO)';
    final meta = state.meta;
    final provider = (meta?['provider'] ?? 'غير محدد').toString().toUpperCase();
    final isDemoData = meta?['is_demo_data'] == true;
    return '$provider (${isDemoData ? 'تجريبي' : 'بيانات سوق حقيقية'})';
  }

  String _dataFreshness(Map<String, dynamic>? meta) {
    final lastUpdate = meta?['last_update'] as String?;
    if (lastUpdate != null && lastUpdate.isNotEmpty) {
      final parsed = DateTime.tryParse(lastUpdate);
      if (parsed != null) {
        final daysAgo = DateTime.now().difference(parsed.toLocal()).inDays;
        if (daysAgo <= 0) return 'حديثة (أقل من يوم)';
        return daysAgo == 1 ? 'منذ يوم واحد' : 'منذ $daysAgo أيام';
      }
    }
    final dataEndDate = meta?['data_end_date'] as String?;
    if (dataEndDate != null && dataEndDate.isNotEmpty) {
      return 'آخر جلسة: $dataEndDate';
    }
    return 'غير متاح';
  }

  String _adjustmentBasis(Map<String, dynamic>? meta) {
    final status = meta?['adjustment_status']?.toString();
    if (status == 'ADJUSTED') {
      return 'معدلة (ADJUSTED)';
    } else if (status == 'LEGACY_ADJUSTED') {
      return 'معدلة سابقًا (LEGACY_ADJUSTED)';
    } else if (status == 'RAW') {
      return 'غير معدلة (RAW)';
    }
    return 'UNKNOWN';
  }

  String _volumeBasis(Map<String, dynamic>? meta) {
    final basis = meta?['volume_basis']?.toString();
    if (basis == null || basis.isEmpty || basis == 'UNKNOWN') {
      return 'مجهولة (UNKNOWN) - لا تُعتمد في التقييم';
    }
    return basis;
  }

  String _calendarVerification(AppState state) {
    final calendarStatus =
        state.meta?['calendar_status']?.toString() ?? 'UNKNOWN';
    return calendarStatus == 'OFFICIAL_SESSION'
        ? 'مؤكد (جلسة رسمية)'
        : 'لا يوجد تقويم رسمي (UNKNOWN)';
  }

  String _corporateActionsCoverage(Map<String, dynamic>? meta) {
    final count = (meta?['corporate_actions_count'] as num?)?.toInt();
    if (count != null && count > 0) {
      return '$count إجراء مؤكد';
    }
    return 'غير متوفرة رسميًا - تحقق يدوي';
  }

  String _indexCoverage(AppState state) {
    final indices = state.dashboard?['indices'] as List?;
    if (indices == null || indices.isEmpty) {
      return 'غير متاح من المصدر';
    }
    return 'EGX30 / EGX70: تاريخ يومي محدود';
  }

  bool _hasDataWarnings(AppState state) => true;

  Widget _buildWarnings() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          'تنبيهات البيانات',
          style: TextStyle(
            fontSize: 12,
            color: AppColors.amber,
            fontWeight: FontWeight.w600,
          ),
        ),
        const SizedBox(height: 6),
        Wrap(
          spacing: 8,
          runSpacing: 6,
          children: const [
            _WarningChip(
              icon: Icons.info_outline,
              label: 'أساس التعديل غير مؤكد',
              arLabel: 'أساس التعديل غير مؤكد (LEGACY / UNKNOWN)',
            ),
            _WarningChip(
              icon: Icons.warning_amber_rounded,
              label: 'أساس الحجم UNKNOWN',
              arLabel: 'أساس الحجم UNKNOWN — لا يُعتمد في السيولة',
            ),
            _WarningChip(
              icon: Icons.calendar_today_outlined,
              label: 'تقويم غير رسمي',
              arLabel: 'تقويم الجلسات غير رسمي (UNKNOWN)',
            ),
          ],
        ),
      ],
    );
  }
}

class _ReadinessItem extends StatelessWidget {
  const _ReadinessItem({required this.label, required this.value});
  final String label;
  final Widget value;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(
        children: [
          Expanded(
            child: Text(
              label,
              style: const TextStyle(fontSize: 13, color: AppColors.muted),
            ),
          ),
          Flexible(child: value),
        ],
      ),
    );
  }
}

class _WarningChip extends StatelessWidget {
  const _WarningChip({
    required this.icon,
    required this.label,
    required this.arLabel,
  });
  final IconData icon;
  final String label;
  final String arLabel;

  @override
  Widget build(BuildContext context) {
    return Chip(
      avatar: Icon(icon, size: 14, color: AppColors.amber),
      label: Text(
        arLabel.isEmpty ? label : arLabel,
        style: const TextStyle(color: AppColors.amber, fontSize: 11),
      ),
      backgroundColor: AppColors.surfaceAlt,
      side: BorderSide(color: AppColors.amber.withValues(alpha: 0.3)),
    );
  }
}

class _DemoTag extends StatelessWidget {
  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: AppColors.amberSoft,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppColors.amber.withValues(alpha: 0.4)),
      ),
      child: const Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(Icons.circle, size: 8, color: AppColors.amber),
          SizedBox(width: 6),
          Text(
            'بيانات تجريبية',
            style: TextStyle(
              color: AppColors.amber,
              fontSize: 12,
              fontWeight: FontWeight.w700,
            ),
          ),
        ],
      ),
    );
  }
}

class _HeroOpportunity extends StatelessWidget {
  const _HeroOpportunity({required this.item, required this.onDetails});
  final Map<String, dynamic> item;
  final VoidCallback onDetails;

  @override
  Widget build(BuildContext context) {
    final action = item['action'] as String?;
    final score = (item['total_score'] as num?)?.toDouble() ?? 0;
    final reasons = (item['reasons'] as List?) ?? const [];
    final risks = (item['risks'] as List?) ?? const [];
    final buyThreshold =
        ((context.watch<AppState>().meta?['config'] as Map?)?['buy_threshold']
                as num?)
            ?.toDouble() ??
        62;
    final heldByGate =
        action == 'HOLD' && score >= buyThreshold && risks.isNotEmpty;
    final headline = action == 'BUY'
        ? 'أقوى توقع صعود اليوم'
        : action == 'SELL'
        ? 'أقوى توقع هبوط اليوم'
        : 'أفضل سهم للمراقبة اليوم';
    final subtitle = heldByGate
        ? 'الدرجة مرتفعة (${score.toStringAsFixed(0)}) لكن الإشارة معلّقة: ${risks.first}'
        : action == 'BUY'
        ? 'التحليل يميل إلى احتمال صعود السهم. الخطة أدناه للتنفيذ اليدوي من تطبيق وسيطك.'
        : action == 'SELL'
        ? 'التحليل يميل إلى ضعف السهم. راجع مراكزك أو تجنب الدخول.'
        : 'لا توجد أفضلية قوية؛ الأفضل المراقبة دون استعجال.';

    return AppCard(
      padding: const EdgeInsets.all(22),
      color: AppColors.surfaceAlt,
      child: LayoutBuilder(
        builder: (context, c) {
          final narrow = c.maxWidth < 640;
          final info = Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 5,
                    ),
                    decoration: BoxDecoration(
                      color: actionSoftColor(action),
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: Text(
                      headline,
                      style: TextStyle(
                        color: actionColor(action),
                        fontWeight: FontWeight.w700,
                        fontSize: 12.5,
                      ),
                    ),
                  ),
                  const Spacer(),
                  ActionChipView(action: action),
                ],
              ),
              const SizedBox(height: 14),
              Wrap(
                crossAxisAlignment: WrapCrossAlignment.center,
                spacing: 10,
                children: [
                  Text(
                    item['symbol'] ?? '',
                    style: const TextStyle(
                      fontSize: 28,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  Text(
                    item['name_ar'] ?? '',
                    style: const TextStyle(
                      fontSize: 16,
                      color: AppColors.muted,
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Row(
                children: [
                  Text(
                    '${money((item['price'] as num?)?.toDouble())} ج.م',
                    style: const TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(width: 10),
                  ChangeText(value: item['change_pct'] as num?),
                  const SizedBox(width: 10),
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 3,
                    ),
                    decoration: BoxDecoration(
                      color: AppColors.surface,
                      borderRadius: BorderRadius.circular(99),
                    ),
                    child: Text(
                      trendLabel(item['trend'] as String?),
                      style: const TextStyle(
                        fontSize: 11,
                        color: AppColors.muted,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 10),
              Text(
                subtitle,
                style: const TextStyle(
                  color: AppColors.muted,
                  fontSize: 13,
                  height: 1.6,
                ),
              ),
              if (reasons.isNotEmpty) ...[
                const SizedBox(height: 12),
                for (final r in reasons.take(2))
                  Padding(
                    padding: const EdgeInsets.only(bottom: 7),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Icon(
                          Icons.check_circle_outline,
                          size: 16,
                          color: AppColors.green,
                        ),
                        const SizedBox(width: 7),
                        Expanded(
                          child: Text(
                            r.toString(),
                            style: const TextStyle(fontSize: 13, height: 1.5),
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                      ],
                    ),
                  ),
              ],
              const SizedBox(height: 14),
              Wrap(
                spacing: 10,
                runSpacing: 10,
                children: [
                  FilledButton.icon(
                    onPressed: onDetails,
                    icon: const Icon(Icons.description_outlined, size: 18),
                    label: const Text('تفاصيل وخطة التداول'),
                  ),
                  OutlinedButton.icon(
                    onPressed: onDetails,
                    icon: const Icon(Icons.show_chart, size: 18),
                    label: const Text('الرسم البياني'),
                  ),
                ],
              ),
            ],
          );
          final scoreBadge = Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              ScoreRing(score: score, action: action, size: narrow ? 96 : 116),
              const SizedBox(height: 8),
              const Text(
                'درجة الاقتناع',
                style: TextStyle(color: AppColors.muted, fontSize: 12),
              ),
            ],
          );

          if (narrow) {
            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Align(alignment: Alignment.centerLeft, child: scoreBadge),
                const SizedBox(height: 14),
                info,
                const SizedBox(height: 16),
                TradePlanCard(signal: item, compact: true),
              ],
            );
          }
          return Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(child: info),
                  const SizedBox(width: 24),
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: scoreBadge,
                  ),
                ],
              ),
              const SizedBox(height: 18),
              TradePlanCard(signal: item, compact: true),
            ],
          );
        },
      ),
    );
  }
}

class _MoversCard extends StatelessWidget {
  const _MoversCard({required this.movers});
  final Map<String, dynamic> movers;

  @override
  Widget build(BuildContext context) {
    final gainers =
        (movers['gainers'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final losers =
        (movers['losers'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'حركة السوق اليوم',
            style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 12),
          Row(
            children: [
              Expanded(
                child: _MoverColumn(
                  title: 'الأكثر ارتفاعًا',
                  items: gainers,
                  positive: true,
                ),
              ),
              Container(width: 1, height: 180, color: AppColors.border),
              const SizedBox(width: 12),
              Expanded(
                child: _MoverColumn(
                  title: 'الأكثر انخفاضًا',
                  items: losers,
                  positive: false,
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _MoverColumn extends StatelessWidget {
  const _MoverColumn({
    required this.title,
    required this.items,
    required this.positive,
  });
  final String title;
  final List<Map<String, dynamic>> items;
  final bool positive;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          title,
          style: TextStyle(
            fontSize: 12.5,
            fontWeight: FontWeight.w700,
            color: positive ? AppColors.green : AppColors.red,
          ),
        ),
        const SizedBox(height: 8),
        if (items.isEmpty)
          const Text('—', style: TextStyle(color: AppColors.muted))
        else
          for (final i in items.take(4))
            InkWell(
              onTap: () => Navigator.of(context).push(
                MaterialPageRoute(
                  builder: (_) =>
                      StockDetailPage(symbol: i['symbol'] as String),
                ),
              ),
              child: Padding(
                padding: const EdgeInsets.symmetric(vertical: 6),
                child: Row(
                  children: [
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            i['symbol'] ?? '',
                            style: const TextStyle(
                              fontWeight: FontWeight.w700,
                              fontSize: 13,
                            ),
                          ),
                          Text(
                            i['name_ar'] ?? '',
                            style: const TextStyle(
                              color: AppColors.muted,
                              fontSize: 10.5,
                            ),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                          ),
                        ],
                      ),
                    ),
                    Text(
                      pct(i['change_pct'] as num?),
                      style: TextStyle(
                        color: positive ? AppColors.green : AppColors.red,
                        fontWeight: FontWeight.w700,
                        fontSize: 12.5,
                      ),
                    ),
                  ],
                ),
              ),
            ),
      ],
    );
  }
}

class _WatchlistCard extends StatelessWidget {
  const _WatchlistCard({
    required this.items,
    required this.onTap,
    required this.onBrowse,
  });
  final List<Map<String, dynamic>> items;
  final ValueChanged<String> onTap;
  final VoidCallback onBrowse;

  @override
  Widget build(BuildContext context) {
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Text(
                'قائمة المراقبة',
                style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
              ),
              const Spacer(),
              Text(
                '${items.length} سهم',
                style: const TextStyle(color: AppColors.muted, fontSize: 12),
              ),
            ],
          ),
          const SizedBox(height: 12),
          if (items.isEmpty)
            Column(
              children: [
                const EmptyState(
                  icon: Icons.star_border,
                  title: 'قائمة المراقبة فارغة',
                  subtitle: 'أضف أسهمًا من صفحة تفاصيل السهم.',
                ),
                OutlinedButton(
                  onPressed: onBrowse,
                  child: const Text('تصفح الأسهم'),
                ),
              ],
            )
          else
            for (final i in items)
              InkWell(
                onTap: () => onTap(i['symbol'] as String),
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 7),
                  child: Row(
                    children: [
                      const Icon(Icons.star, size: 16, color: AppColors.amber),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              i['symbol'] ?? '',
                              style: const TextStyle(
                                fontWeight: FontWeight.w700,
                                fontSize: 13.5,
                              ),
                            ),
                            Text(
                              i['name_ar'] ?? '',
                              style: const TextStyle(
                                color: AppColors.muted,
                                fontSize: 11,
                              ),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                            ),
                          ],
                        ),
                      ),
                      if (i['signal'] != null)
                        ActionChipView(
                          action: i['signal'] as String,
                          compact: true,
                        ),
                      const SizedBox(width: 8),
                      ChangeText(
                        value: i['change_pct'] as num?,
                        fontSize: 11.5,
                      ),
                    ],
                  ),
                ),
              ),
        ],
      ),
    );
  }
}

class _Disclaimer extends StatelessWidget {
  const _Disclaimer({required this.text});
  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AppColors.border),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Icon(Icons.info_outline, size: 18, color: AppColors.muted),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              text.isEmpty ? 'أداة مساعدة على القرار فقط.' : text,
              style: const TextStyle(
                fontSize: 11.5,
                color: AppColors.muted,
                height: 1.6,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
