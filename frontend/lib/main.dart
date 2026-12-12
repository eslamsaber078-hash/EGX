import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:provider/provider.dart';

import 'app_shell.dart';
import 'core/api.dart';
import 'core/smooth_scroll.dart';
import 'core/theme.dart';
import 'state/app_state.dart';

void main() {
  runApp(const EgxIntelligenceApp());
}

class EgxIntelligenceApp extends StatelessWidget {
  const EgxIntelligenceApp({super.key});

  @override
  Widget build(BuildContext context) {
    return ChangeNotifierProvider(
      create: (_) => AppState(ApiClient())
        ..init()
        ..startAutoRefresh(),
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        title: 'ذكاء البورصة المصرية',
        theme: buildTheme(),
        scrollBehavior: const SmoothScrollBehavior(),
        locale: const Locale('ar'),
        supportedLocales: const [Locale('ar'), Locale('en')],
        localizationsDelegates: const [
          GlobalMaterialLocalizations.delegate,
          GlobalWidgetsLocalizations.delegate,
          GlobalCupertinoLocalizations.delegate,
        ],
        home: const AppShell(),
      ),
    );
  }
}
