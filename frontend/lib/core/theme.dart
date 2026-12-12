import 'package:flutter/material.dart';

class AppColors {
  static const bg = Color(0xFF07101D);
  static const surface = Color(0xFF0E1A2B);
  static const surfaceAlt = Color(0xFF13233A);
  static const border = Color(0xFF1D3350);
  static const text = Color(0xFFEAF1FB);
  static const muted = Color(0xFF93A6C2);
  static const green = Color(0xFF22C55E);
  static const greenSoft = Color(0xFF123B28);
  static const red = Color(0xFFF04438);
  static const redSoft = Color(0xFF3D1A20);
  static const amber = Color(0xFFF5A524);
  static const amberSoft = Color(0xFF3A2C12);
  static const blue = Color(0xFF4C8DFF);
}

ThemeData buildTheme() {
  final base = ThemeData(
    useMaterial3: true,
    brightness: Brightness.dark,
    fontFamily: 'Tajawal',
    scaffoldBackgroundColor: AppColors.bg,
    colorScheme: const ColorScheme.dark(
      primary: AppColors.green,
      secondary: AppColors.blue,
      surface: AppColors.surface,
      error: AppColors.red,
      onSurface: AppColors.text,
    ),
  );
  return base.copyWith(
    textTheme: base.textTheme.apply(
      fontFamily: 'Tajawal',
      bodyColor: AppColors.text,
      displayColor: AppColors.text,
    ),
    appBarTheme: const AppBarTheme(
      backgroundColor: Colors.transparent,
      elevation: 0,
      centerTitle: false,
      foregroundColor: AppColors.text,
    ),
    dividerTheme: const DividerThemeData(color: AppColors.border, thickness: 1),
    cardTheme: CardThemeData(
      color: AppColors.surface,
      elevation: 0,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(18),
        side: const BorderSide(color: AppColors.border),
      ),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: AppColors.surfaceAlt,
      hintStyle: const TextStyle(color: AppColors.muted),
      contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(12),
        borderSide: const BorderSide(color: AppColors.border),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(12),
        borderSide: const BorderSide(color: AppColors.border),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(12),
        borderSide: const BorderSide(color: AppColors.green),
      ),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: AppColors.green,
        foregroundColor: const Color(0xFF04140C),
        padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
        textStyle: const TextStyle(fontFamily: 'Tajawal', fontWeight: FontWeight.w700, fontSize: 15),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: AppColors.text,
        side: const BorderSide(color: AppColors.border),
        padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      ),
    ),
    chipTheme: base.chipTheme.copyWith(
      backgroundColor: AppColors.surfaceAlt,
      selectedColor: AppColors.greenSoft,
      side: const BorderSide(color: AppColors.border),
      labelStyle: const TextStyle(fontFamily: 'Tajawal', color: AppColors.text),
    ),
    progressIndicatorTheme: const ProgressIndicatorThemeData(color: AppColors.green),
    snackBarTheme: SnackBarThemeData(
      backgroundColor: AppColors.surfaceAlt,
      contentTextStyle: const TextStyle(fontFamily: 'Tajawal', color: AppColors.text),
      behavior: SnackBarBehavior.floating,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
    ),
  );
}

Color actionColor(String? action) {
  switch (action) {
    case 'BUY':
      return AppColors.green;
    case 'SELL':
      return AppColors.red;
    default:
      return AppColors.amber;
  }
}

Color actionSoftColor(String? action) {
  switch (action) {
    case 'BUY':
      return AppColors.greenSoft;
    case 'SELL':
      return AppColors.redSoft;
    default:
      return AppColors.amberSoft;
  }
}

String actionLabel(String? action) {
  switch (action) {
    case 'BUY':
      return 'شراء';
    case 'SELL':
      return 'بيع';
    default:
      return 'انتظار';
  }
}

String trendLabel(String? trend) {
  switch (trend) {
    case 'up':
      return 'اتجاه صاعد';
    case 'down':
      return 'اتجاه هابط';
    default:
      return 'اتجاه عرضي';
  }
}
