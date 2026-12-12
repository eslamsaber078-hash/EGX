import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'core/theme.dart';
import 'pages/advisor_page.dart';
import 'pages/alerts_page.dart';
import 'pages/backtest_page.dart';
import 'pages/dashboard_page.dart';
import 'pages/opportunities_page.dart';
import 'pages/portfolio_page.dart';
import 'pages/screener_page.dart';
import 'pages/settings_page.dart';
import 'state/app_state.dart';
import 'widgets/page_header.dart';

class AppShell extends StatefulWidget {
  const AppShell({super.key});

  @override
  State<AppShell> createState() => _AppShellState();
}

class _AppShellState extends State<AppShell> {
  int _index = 0;
  final GlobalKey<ScaffoldState> _scaffoldKey = GlobalKey<ScaffoldState>();

  static const _items = [
    (title: 'الرئيسية', icon: Icons.dashboard_outlined, activeIcon: Icons.dashboard),
    (title: 'المرشد', icon: Icons.support_agent_outlined, activeIcon: Icons.support_agent),
    (title: 'الفرص المبكرة', icon: Icons.bolt_outlined, activeIcon: Icons.bolt),
    (title: 'فرز الأسهم', icon: Icons.candlestick_chart_outlined, activeIcon: Icons.candlestick_chart),
    (title: 'المحفظة', icon: Icons.account_balance_wallet_outlined, activeIcon: Icons.account_balance_wallet),
    (title: 'اختبار تاريخي', icon: Icons.science_outlined, activeIcon: Icons.science),
    (title: 'التنبيهات', icon: Icons.notifications_outlined, activeIcon: Icons.notifications),
    (title: 'الإعدادات', icon: Icons.settings_outlined, activeIcon: Icons.settings),
  ];

  void _select(int i) {
    setState(() => _index = i);
    if (_scaffoldKey.currentState?.isDrawerOpen == true) Navigator.pop(context);
  }

  Widget _page() {
    switch (_index) {
      case 0:
        return DashboardPage(onOpenScreener: () => _select(3), onOpenAlerts: () => _select(6));
      case 1:
        return const AdvisorPage();
      case 2:
        return const OpportunitiesPage();
      case 3:
        return const ScreenerPage();
      case 4:
        return const PortfolioPage();
      case 5:
        return const BacktestPage();
      case 6:
        return const AlertsPage();
      default:
        return const SettingsPage();
    }
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final wide = constraints.maxWidth >= 1000;
        if (wide) {
          return Scaffold(
            body: SafeArea(
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _SideNav(index: _index, onSelect: _select, items: _items),
                  const VerticalDivider(width: 1, color: AppColors.border),
                  Expanded(child: _page()),
                ],
              ),
            ),
          );
        }
        return Scaffold(
          key: _scaffoldKey,
          drawer: Drawer(
            backgroundColor: AppColors.surface,
            child: SafeArea(child: _SideNav(index: _index, onSelect: _select, items: _items, inDrawer: true)),
          ),
          body: SafeArea(
            child: Column(
              children: [
                _MobileBar(
                  title: _items[_index].title,
                  onMenu: () => _scaffoldKey.currentState?.openDrawer(),
                  onAlerts: () => _select(6),
                ),
                Expanded(child: _page()),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _Brand extends StatelessWidget {
  const _Brand();

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        Container(
          width: 42,
          height: 42,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: AppColors.greenSoft,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: AppColors.green.withValues(alpha: 0.4)),
          ),
          child: const Icon(Icons.show_chart, color: AppColors.green, size: 24),
        ),
        const SizedBox(width: 10),
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            Text('ذكاء البورصة', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: AppColors.text)),
            const Text('EGX Intelligence', style: TextStyle(fontSize: 10.5, color: AppColors.muted)),
          ],
        ),
      ],
    );
  }
}

class _SideNav extends StatelessWidget {
  const _SideNav({required this.index, required this.onSelect, required this.items, this.inDrawer = false});
  final int index;
  final ValueChanged<int> onSelect;
  final List<({String title, IconData icon, IconData activeIcon})> items;
  final bool inDrawer;

  @override
  Widget build(BuildContext context) {
    final unread = context.watch<AppState>().unread;
    return Container(
      width: 236,
      color: inDrawer ? AppColors.surface : AppColors.bg,
      padding: const EdgeInsets.fromLTRB(16, 20, 16, 16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const _Brand(),
          const SizedBox(height: 24),
          for (var i = 0; i < items.length; i++)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: _NavItem(
                label: items[i].title,
                icon: index == i ? items[i].activeIcon : items[i].icon,
                selected: index == i,
                trailing: i == 6 && unread > 0 ? unread : null,
                onTap: () => onSelect(i),
              ),
            ),
          const Spacer(),
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(color: AppColors.surface, borderRadius: BorderRadius.circular(14), border: Border.all(color: AppColors.border)),
            child: const Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Icon(Icons.shield_outlined, size: 16, color: AppColors.amber),
                    SizedBox(width: 6),
                    Text('أداة مساعدة', style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: AppColors.text)),
                  ],
                ),
                SizedBox(height: 6),
                Text('لا تنفذ أوامر تداول حقيقية. القرار النهائي مسؤوليتك.',
                    style: TextStyle(fontSize: 11, color: AppColors.muted, height: 1.5)),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _NavItem extends StatelessWidget {
  const _NavItem({required this.label, required this.icon, required this.selected, required this.onTap, this.trailing});
  final String label;
  final IconData icon;
  final bool selected;
  final VoidCallback onTap;
  final int? trailing;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: selected ? AppColors.surfaceAlt : Colors.transparent,
      borderRadius: BorderRadius.circular(12),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(12),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 12),
          child: Row(
            children: [
              Icon(icon, size: 20, color: selected ? AppColors.green : AppColors.muted),
              const SizedBox(width: 10),
              Expanded(
                child: Text(label,
                    style: TextStyle(
                      color: selected ? AppColors.text : AppColors.muted,
                      fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                      fontSize: 14.5,
                    )),
              ),
              if (trailing != null)
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                  decoration: BoxDecoration(color: AppColors.red, borderRadius: BorderRadius.circular(99)),
                  child: Text('$trailing', style: const TextStyle(color: Colors.white, fontSize: 10, fontWeight: FontWeight.w700)),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _MobileBar extends StatelessWidget {
  const _MobileBar({required this.title, required this.onMenu, required this.onAlerts});
  final String title;
  final VoidCallback onMenu;
  final VoidCallback onAlerts;

  @override
  Widget build(BuildContext context) {
    final state = context.watch<AppState>();
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: const BoxDecoration(
        color: AppColors.bg,
        border: Border(bottom: BorderSide(color: AppColors.border)),
      ),
      child: Row(
        children: [
          IconButton(onPressed: onMenu, icon: const Icon(Icons.menu, color: AppColors.text)),
          Expanded(
            child: Text(title, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: AppColors.text)),
          ),
          NavIconButton(
            icon: state.refreshing ? Icons.hourglass_top : Icons.refresh,
            tooltip: 'تحديث البيانات',
            onPressed: state.refreshing
                ? null
                : () async {
                    try {
                      await state.refreshMarket();
                    } catch (e) {
                      if (context.mounted) {
                        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('فشل التحديث: $e')));
                      }
                    }
                  },
          ),
          const SizedBox(width: 8),
          NavIconButton(icon: Icons.notifications_outlined, badge: state.unread, onPressed: onAlerts),
        ],
      ),
    );
  }
}
