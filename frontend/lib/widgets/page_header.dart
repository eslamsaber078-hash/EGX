import 'package:flutter/material.dart';

import '../core/theme.dart';

class PageHeader extends StatelessWidget {
  const PageHeader({super.key, required this.title, this.subtitle, this.actions = const []});
  final String title;
  final String? subtitle;
  final List<Widget> actions;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 20),
      child: Wrap(
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 12,
        runSpacing: 10,
        children: [
          Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(title, style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w700, color: AppColors.text)),
              if (subtitle != null)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(subtitle!, style: const TextStyle(color: AppColors.muted, fontSize: 13)),
                ),
            ],
          ),
          if (actions.isNotEmpty) Wrap(spacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: actions),
        ],
      ),
    );
  }
}

class NavIconButton extends StatelessWidget {
  const NavIconButton({super.key, required this.icon, this.onPressed, this.badge = 0, this.tooltip});
  final IconData icon;
  final VoidCallback? onPressed;
  final int badge;
  final String? tooltip;

  @override
  Widget build(BuildContext context) {
    final button = IconButton(
      onPressed: onPressed,
      icon: Icon(icon, color: AppColors.muted),
      tooltip: tooltip,
      style: IconButton.styleFrom(
        backgroundColor: AppColors.surface,
        side: const BorderSide(color: AppColors.border),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      ),
    );
    if (badge <= 0) return button;
    return Stack(
      clipBehavior: Clip.none,
      children: [
        button,
        Positioned(
          top: -4,
          left: -4,
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 1),
            decoration: BoxDecoration(color: AppColors.red, borderRadius: BorderRadius.circular(99)),
            child: Text('$badge', style: const TextStyle(color: Colors.white, fontSize: 10, fontWeight: FontWeight.w700)),
          ),
        ),
      ],
    );
  }
}

class RangeChips extends StatelessWidget {
  const RangeChips({super.key, required this.ranges, required this.selected, required this.onSelect});
  final List<String> ranges;
  final String selected;
  final ValueChanged<String> onSelect;

  @override
  Widget build(BuildContext context) {
    return Wrap(
      spacing: 8,
      children: ranges.map((r) {
        final active = r == selected;
        return ChoiceChip(
          label: Text(r),
          selected: active,
          onSelected: (_) => onSelect(r),
          labelStyle: TextStyle(color: active ? AppColors.green : AppColors.muted, fontWeight: FontWeight.w700, fontSize: 12),
          selectedColor: AppColors.greenSoft,
          backgroundColor: AppColors.surfaceAlt,
          side: BorderSide(color: active ? AppColors.green.withValues(alpha: 0.6) : AppColors.border),
          showCheckmark: false,
        );
      }).toList(),
    );
  }
}
