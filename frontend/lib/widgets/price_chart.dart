import 'package:fl_chart/fl_chart.dart';
import 'package:flutter/material.dart';

import '../core/format.dart';
import '../core/theme.dart';

class PriceLineChart extends StatelessWidget {
  const PriceLineChart({
    super.key,
    required this.dates,
    required this.values,
    this.height = 260,
    this.color = AppColors.green,
    this.showArea = true,
  });

  final List<String> dates;
  final List<double> values;
  final double height;
  final Color color;
  final bool showArea;

  @override
  Widget build(BuildContext context) {
    if (values.length < 2) {
      return SizedBox(
        height: height,
        child: const Center(
          child: Text(
            'لا توجد بيانات كافية للرسم',
            style: TextStyle(color: AppColors.muted),
          ),
        ),
      );
    }
    final spots = [
      for (var i = 0; i < values.length; i++) FlSpot(i.toDouble(), values[i]),
    ];
    final minV = values.reduce((a, b) => a < b ? a : b);
    final maxV = values.reduce((a, b) => a > b ? a : b);
    final pad = (maxV - minV) * 0.12 + 0.5;
    final labelStep = (values.length / 5).ceil().clamp(1, 1000);

    return SizedBox(
      height: height,
      child: RepaintBoundary(
        child: LineChart(
          LineChartData(
            minY: minV - pad,
            maxY: maxV + pad,
            minX: 0,
            maxX: (values.length - 1).toDouble(),
            gridData: FlGridData(
              show: true,
              drawVerticalLine: false,
              horizontalInterval: ((maxV - minV) / 4).clamp(
                0.5,
                double.infinity,
              ),
              getDrawingHorizontalLine: (_) =>
                  const FlLine(color: AppColors.border, strokeWidth: 1),
            ),
            borderData: FlBorderData(show: false),
            titlesData: FlTitlesData(
              topTitles: const AxisTitles(
                sideTitles: SideTitles(showTitles: false),
              ),
              rightTitles: const AxisTitles(
                sideTitles: SideTitles(showTitles: false),
              ),
              leftTitles: const AxisTitles(
                sideTitles: SideTitles(showTitles: false),
              ),
              bottomTitles: AxisTitles(
                sideTitles: SideTitles(
                  showTitles: true,
                  reservedSize: 28,
                  interval: labelStep.toDouble(),
                  getTitlesWidget: (value, meta) {
                    final idx = value.round();
                    if (idx < 0 || idx >= dates.length) {
                      return const SizedBox.shrink();
                    }
                    return Padding(
                      padding: const EdgeInsets.only(top: 8),
                      child: Text(
                        shortDate(dates[idx]),
                        style: const TextStyle(
                          color: AppColors.muted,
                          fontSize: 10,
                        ),
                      ),
                    );
                  },
                ),
              ),
            ),
            lineTouchData: LineTouchData(
              touchTooltipData: LineTouchTooltipData(
                getTooltipColor: (_) => AppColors.surfaceAlt,
                getTooltipItems: (touched) => touched.map((t) {
                  final idx = t.x.round().clamp(0, dates.length - 1);
                  return LineTooltipItem(
                    '${money(values[idx])} ج.م\n${dateLabel(dates[idx])}',
                    const TextStyle(
                      color: AppColors.text,
                      fontSize: 11,
                      fontFamily: 'Tajawal',
                    ),
                  );
                }).toList(),
              ),
            ),
            lineBarsData: [
              LineChartBarData(
                spots: spots,
                isCurved: true,
                curveSmoothness: 0.18,
                barWidth: 2.4,
                color: color,
                dotData: const FlDotData(show: false),
                belowBarData: BarAreaData(
                  show: showArea,
                  gradient: LinearGradient(
                    begin: Alignment.topCenter,
                    end: Alignment.bottomCenter,
                    colors: [
                      color.withValues(alpha: 0.22),
                      color.withValues(alpha: 0.0),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
