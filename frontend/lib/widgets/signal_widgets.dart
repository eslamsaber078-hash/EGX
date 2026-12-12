import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/format.dart';
import '../core/theme.dart';
import '../state/app_state.dart';
import 'common.dart';

class SignalTile extends StatelessWidget {
  const SignalTile({
    super.key,
    required this.item,
    this.onTap,
    this.dense = false,
  });
  final Map<String, dynamic> item;
  final VoidCallback? onTap;
  final bool dense;

  @override
  Widget build(BuildContext context) {
    final action = item['action'] as String?;
    final score = (item['total_score'] as num?)?.toDouble() ?? 0;
    final risks = (item['risks'] as List?) ?? const [];
    final buyThreshold =
        ((context.watch<AppState>().meta?['config'] as Map?)?['buy_threshold'] as num?)?.toDouble() ??
            62;
    final heldByGate = action == 'HOLD' && score >= buyThreshold && risks.isNotEmpty;
    return AppCard(
      padding: EdgeInsets.symmetric(
        horizontal: dense ? 14 : 18,
        vertical: dense ? 12 : 16,
      ),
      onTap: onTap,
      child: Row(
        children: [
          ScoreRing(score: score, action: action, size: dense ? 54 : 64),
          const SizedBox(width: 14),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Row(
                  children: [
                    Text(
                      item['symbol'] ?? '',
                      style: const TextStyle(
                        fontWeight: FontWeight.w700,
                        fontSize: 16,
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        item['name_ar'] ?? '',
                        style: const TextStyle(
                          color: AppColors.muted,
                          fontSize: 12.5,
                        ),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                Row(
                  children: [
                    ActionChipView(action: action, compact: true),
                    if (item['state'] == 'EXPIRED' || item['state'] == 'INVALIDATED')
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: _StateChip(
                          label: item['state_ar']?.toString() ?? 'منتهية',
                          expired: item['state'] == 'EXPIRED',
                          reason: item['freshness_reason_ar']?.toString(),
                        ),
                      ),
                    const SizedBox(width: 8),
                    if (!dense)
                      Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 8,
                          vertical: 4,
                        ),
                        decoration: BoxDecoration(
                          color: AppColors.surfaceAlt,
                          borderRadius: BorderRadius.circular(999),
                        ),
                        child: Text(
                          trendLabel(item['trend'] as String?),
                          style: const TextStyle(
                            fontSize: 11,
                            color: AppColors.muted,
                          ),
                        ),
                      ),
                    if (item['verified'] == true)
                      const Padding(
                        padding: EdgeInsets.only(right: 8),
                        child: Tooltip(
                          message:
                              'سعر الإغلاق موثق ومطابق للمصدر الثاني (TradingView)',
                          child: Icon(
                            Icons.verified_outlined,
                            size: 15,
                            color: AppColors.green,
                          ),
                        ),
                      )
                    else if (item['verified'] == false)
                      const Padding(
                        padding: EdgeInsets.only(right: 8),
                        child: Tooltip(
                          message:
                              'لم يُتحقق من سعر الإغلاق مقابل المصدر الثاني — الإشارة معلقة',
                          child: Icon(
                            Icons.warning_amber_rounded,
                            size: 15,
                            color: AppColors.amber,
                          ),
                        ),
                      ),
                  ],
                ),
                if (heldByGate)
                  Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Row(
                      children: [
                        const Icon(Icons.info_outline, size: 13, color: AppColors.amber),
                        const SizedBox(width: 4),
                        Expanded(
                          child: Text(
                            'الدرجة مرتفعة لكن الإشارة معلّقة: ${risks.first}',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(fontSize: 10.5, color: AppColors.amber, height: 1.4),
                          ),
                        ),
                      ],
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(width: 12),
          Column(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              Text(
                money((item['price'] as num?)?.toDouble()),
                style: const TextStyle(
                  fontWeight: FontWeight.w700,
                  fontSize: 15,
                ),
              ),
              const SizedBox(height: 4),
              ChangeText(value: item['change_pct'] as num?, fontSize: 12),
              const SizedBox(height: 4),
              Text(
                timeAgo(item['created_at'] as String?),
                style: const TextStyle(fontSize: 10.5, color: AppColors.muted),
              ),
              if (!dense && item['data_date'] != null)
                Text(
                  'جلسة ${shortDate(item['data_date'] as String?)}',
                  style: const TextStyle(fontSize: 10, color: AppColors.muted),
                ),
            ],
          ),
        ],
      ),
    );
  }
}

class TradePlanCard extends StatelessWidget {
  const TradePlanCard({super.key, required this.signal, this.compact = false});
  final Map<String, dynamic> signal;
  final bool compact;

  @override
  Widget build(BuildContext context) {
    final action = signal['action'] as String?;
    final state = signal['state'] as String?;
    final isBuy = action == 'BUY';
    final isSell = action == 'SELL';
    // A stale or invalidated plan must never read as a current trade setup.
    if (state == 'EXPIRED' || state == 'INVALIDATED') {
      return AppCard(
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(
              state == 'EXPIRED' ? Icons.hourglass_disabled : Icons.cancel_outlined,
              size: 18,
              color: state == 'EXPIRED' ? AppColors.amber : AppColors.red,
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'توصية ${signal['state_ar'] ?? (state == 'EXPIRED' ? 'منتهية' : 'ملغاة')}',
                    style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    signal['freshness_reason_ar']?.toString() ??
                        'لا تُعرض هذه الخطة كتوصية حالية. حدّث البيانات لإعادة التقييم.',
                    style: const TextStyle(color: AppColors.muted, height: 1.6, fontSize: 12.5),
                  ),
                ],
              ),
            ),
          ],
        ),
      );
    }
    if (!isBuy && !isSell) {
      return AppCard(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'لا توجد صفقة مقترحة الآن',
              style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 6),
            const Text(
              'السهم في منطقة انتظار. راقب اختراق المقاومة أو ارتداد الدعم قبل اتخاذ قرار.',
              style: TextStyle(
                color: AppColors.muted,
                height: 1.6,
                fontSize: 13,
              ),
            ),
            if ((signal['risks'] as List?)?.isNotEmpty == true) ...[
              const SizedBox(height: 12),
              _RiskLine(text: (signal['risks'] as List).first.toString()),
            ],
          ],
        ),
      );
    }

    final entryLow = (signal['entry_low'] as num?)?.toDouble();
    final entryHigh = (signal['entry_high'] as num?)?.toDouble();
    final stop = (signal['stop_loss'] as num?)?.toDouble();
    final t1 = (signal['target1'] as num?)?.toDouble();
    final t2 = (signal['target2'] as num?)?.toDouble();
    final rr = (signal['risk_reward'] as num?)?.toDouble();

    final cells = <Widget>[
      _PlanCell(
        label: isBuy ? 'منطقة الدخول' : 'منطقة الخروج',
        value: entryLow != null && entryHigh != null
            ? '${money(entryLow)} - ${money(entryHigh)}'
            : '—',
        color: AppColors.blue,
      ),
      _PlanCell(label: 'وقف الخسارة', value: money(stop), color: AppColors.red),
      _PlanCell(label: 'الهدف الأول', value: money(t1), color: AppColors.green),
      _PlanCell(
        label: 'الهدف الثاني',
        value: money(t2),
        color: AppColors.green,
      ),
      _PlanCell(
        label: 'العائد/المخاطرة',
        value: rr == null ? '—' : '${rr.toStringAsFixed(2)} : 1',
        color: AppColors.amber,
      ),
    ];

    return AppCard(
      padding: EdgeInsets.all(compact ? 16 : 20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(Icons.flag_outlined, size: 18, color: AppColors.blue),
              const SizedBox(width: 8),
              const Text(
                'خطة التداول المقترحة',
                style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
              ),
              const Spacer(),
              ActionChipView(action: action, compact: true),
            ],
          ),
          const SizedBox(height: 14),
          LayoutBuilder(
            builder: (context, c) {
              final cols = c.maxWidth > 620
                  ? 5
                  : c.maxWidth > 420
                  ? 2
                  : 1;
              final width = cols == 1
                  ? c.maxWidth
                  : (c.maxWidth - 10 * (cols - 1)) / cols;
              return Wrap(
                spacing: 10,
                runSpacing: 10,
                children: cells
                    .map((c2) => SizedBox(width: width, child: c2))
                    .toList(),
              );
            },
          ),
          if (!compact) ...[
            const SizedBox(height: 14),
            Text(
              isBuy
                  ? 'السيناريو: شراء قرب منطقة الدخول، مع وقف خسارة واضح، وأهداف محددة. لا تطارد السعر بعد ارتفاعه.'
                  : 'السيناريو: تقليل التعرض أو الخروج. لا تنفذ بيعًا قصيرًا إن لم يكن متاحًا لدى وسيطك.',
              style: const TextStyle(
                color: AppColors.muted,
                fontSize: 12.5,
                height: 1.6,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _PlanCell extends StatelessWidget {
  const _PlanCell({
    required this.label,
    required this.value,
    required this.color,
  });
  final String label;
  final String value;
  final Color color;

  @override
  Widget build(BuildContext context) {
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
          Text(
            label,
            style: const TextStyle(fontSize: 11.5, color: AppColors.muted),
          ),
          const SizedBox(height: 5),
          Text(
            value,
            style: TextStyle(
              fontSize: 15,
              fontWeight: FontWeight.w700,
              color: color,
            ),
          ),
        ],
      ),
    );
  }
}

class ReasonsCard extends StatelessWidget {
  const ReasonsCard({super.key, required this.signal});
  final Map<String, dynamic> signal;

  @override
  Widget build(BuildContext context) {
    final reasons = (signal['reasons'] as List?) ?? const [];
    final risks = (signal['risks'] as List?) ?? const [];
    return AppCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'لماذا هذه الإشارة؟',
            style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 12),
          if (reasons.isEmpty)
            const Text(
              'لا توجد أسباب مسجلة.',
              style: TextStyle(color: AppColors.muted),
            )
          else
            ...reasons.map(
              (r) => Padding(
                padding: const EdgeInsets.only(bottom: 10),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Icon(
                      Icons.check_circle_outline,
                      size: 17,
                      color: AppColors.green,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        r.toString(),
                        style: const TextStyle(fontSize: 13.5, height: 1.55),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          if (risks.isNotEmpty) ...[
            const Divider(height: 22),
            const Text(
              'مخاطر يجب الانتباه لها',
              style: TextStyle(
                fontSize: 14,
                fontWeight: FontWeight.w700,
                color: AppColors.amber,
              ),
            ),
            const SizedBox(height: 10),
            ...risks.map((r) => _RiskLine(text: r.toString())),
          ],
        ],
      ),
    );
  }
}

class _StateChip extends StatelessWidget {
  const _StateChip({required this.label, required this.expired, this.reason});
  final String label;
  final bool expired;
  final String? reason;

  @override
  Widget build(BuildContext context) {
    final color = expired ? AppColors.amber : AppColors.red;
    return Tooltip(
      message: reason ?? label,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
        decoration: BoxDecoration(
          color: color.withValues(alpha: 0.12),
          borderRadius: BorderRadius.circular(999),
          border: Border.all(color: color.withValues(alpha: 0.45)),
        ),
        child: Text(
          label,
          style: TextStyle(fontSize: 10, fontWeight: FontWeight.w700, color: color),
        ),
      ),
    );
  }
}

class _RiskLine extends StatelessWidget {
  const _RiskLine({required this.text});
  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Icon(
            Icons.warning_amber_rounded,
            size: 17,
            color: AppColors.amber,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              text,
              style: const TextStyle(
                fontSize: 13,
                color: AppColors.muted,
                height: 1.5,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
