import 'dart:async';

import 'package:flutter/foundation.dart';

import '../core/api.dart';

class AppState extends ChangeNotifier {
  AppState(this.api);

  final ApiClient api;
  Map<String, dynamic>? meta;
  Map<String, dynamic>? dashboard;
  bool loading = true;
  bool refreshing = false;
  String? error;
  int unread = 0;
  DateTime? lastAutoRefresh;
  Timer? _autoTimer;
  bool _disposed = false;

  bool get demoMode => meta?['demo_mode'] == true;

  void _notify() {
    if (!_disposed) notifyListeners();
  }

  void startAutoRefresh({Duration interval = const Duration(seconds: 60)}) {
    _autoTimer?.cancel();
    _autoTimer = Timer.periodic(interval, (_) async {
      if (_disposed || refreshing || loading) return;
      await reload();
    });
  }

  @override
  void dispose() {
    _disposed = true;
    _autoTimer?.cancel();
    super.dispose();
  }

  Future<void> init() async {
    loading = true;
    error = null;
    _notify();
    try {
      final results = await Future.wait([api.meta(), api.dashboard()]);
      if (_disposed) return;
      meta = results[0];
      dashboard = results[1];
      lastAutoRefresh = DateTime.now();
      await _loadUnread();
    } catch (e) {
      if (_disposed) return;
      error = e.toString();
    } finally {
      loading = false;
      _notify();
    }
  }

  Future<void> reload() async {
    try {
      final results = await Future.wait([api.meta(), api.dashboard()]);
      if (_disposed) return;
      meta = results[0];
      dashboard = results[1];
      error = null;
      lastAutoRefresh = DateTime.now();
      await _loadUnread();
      _notify();
    } catch (e) {
      if (_disposed) return;
      error = e.toString();
      _notify();
    }
  }

  Future<void> refreshMarket() async {
    if (_disposed || refreshing) return;
    refreshing = true;
    _notify();
    try {
      final result = await api.refresh();
      if (_disposed) return;
      final dash = result['dashboard'];
      if (dash is Map<String, dynamic>) dashboard = dash;
      meta = await api.meta();
      if (_disposed) return;
      await _loadUnread();
      error = null;
    } catch (e) {
      if (!_disposed) {
        error = e.toString();
      }
      rethrow;
    } finally {
      refreshing = false;
      _notify();
    }
  }

  Future<void> _loadUnread() async {
    try {
      final n = await api.notifications();
      if (_disposed) return;
      unread = (n['unread'] as num?)?.toInt() ?? 0;
    } catch (_) {
      if (!_disposed) unread = 0;
    }
  }

  Future<void> markRead(int id) async {
    await api.readNotification(id);
    if (_disposed) return;
    unread = (unread - 1).clamp(0, 1 << 30);
    _notify();
  }

  Future<void> markAllRead() async {
    await api.readAllNotifications();
    if (_disposed) return;
    unread = 0;
    _notify();
  }
}
