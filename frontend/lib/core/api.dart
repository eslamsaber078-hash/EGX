import 'dart:convert';

import 'package:http/http.dart' as http;

class ApiException implements Exception {
  ApiException(this.message, [this.statusCode]);
  final String message;
  final int? statusCode;
  @override
  String toString() => message;
}

class ApiClient {
  ApiClient({
    String? baseUrl,
    String? apiToken,
    http.Client? client,
  })  : baseUrl = baseUrl ?? defaultBaseUrl,
        apiToken = (apiToken ?? defaultApiToken).trim(),
        _client = client ?? http.Client();

  static const String defaultBaseUrl = String.fromEnvironment(
    'API_BASE',
    defaultValue: 'http://127.0.0.1:8000/api',
  );
  static const String defaultApiToken = String.fromEnvironment('API_TOKEN');

  final String baseUrl;
  final String apiToken;
  final http.Client _client;

  bool get hasApiToken => apiToken.isNotEmpty;

  Future<dynamic> _send(String method, String path, {Map<String, dynamic>? body, Map<String, String>? query}) async {
    final uri = Uri.parse('$baseUrl$path').replace(queryParameters: query);
    try {
      late http.Response res;
      final headers = {
        'Content-Type': 'application/json',
        if (apiToken.isNotEmpty) 'X-API-Key': apiToken,
      };
      switch (method) {
        case 'POST':
          res = await _client.post(uri, headers: headers, body: body == null ? null : jsonEncode(body)).timeout(const Duration(seconds: 300));
          break;
        case 'PUT':
          res = await _client.put(uri, headers: headers, body: jsonEncode(body)).timeout(const Duration(seconds: 30));
          break;
        case 'DELETE':
          res = await _client.delete(uri, headers: headers).timeout(const Duration(seconds: 30));
          break;
        default:
          res = await _client.get(uri, headers: headers).timeout(const Duration(seconds: 30));
      }
      final decoded = res.body.isEmpty ? null : jsonDecode(utf8.decode(res.bodyBytes));
      if (res.statusCode == 401) {
        throw ApiException(
          hasApiToken
              ? 'غير مصرح (401): رمز API_TOKEN الممرّر للواجهة غير مطابق لرمز الخادم.'
              : 'غير مصرح (401): رمز API_TOKEN غير مضبوط في الواجهة. شغّل التطبيق عبر run_frontend.bat أو مرّر --dart-define=API_TOKEN.',
          401,
        );
      }
      if (res.statusCode == 503) {
        throw ApiException(
          'الخادم غير مهيأ للمصادقة (503): تأكد من ضبط API_AUTH_TOKEN في backend/.env.',
          503,
        );
      }
      if (res.statusCode >= 400) {
        String msg = 'تعذر تحميل البيانات';
        if (decoded is Map && decoded['detail'] != null) msg = decoded['detail'].toString();
        throw ApiException(msg, res.statusCode);
      }
      return decoded;
    } on ApiException {
      rethrow;
    } catch (e) {
      throw ApiException('تعذر الاتصال بالخادم. تأكد من تشغيل الباك إند.');
    }
  }

  Future<Map<String, dynamic>> dashboard() async => Map<String, dynamic>.from(await _send('GET', '/dashboard'));
  Future<Map<String, dynamic>> meta() async => Map<String, dynamic>.from(await _send('GET', '/meta'));

  Future<Map<String, dynamic>> advisor({double capital = 100000, double riskPct = 1.0}) async =>
      Map<String, dynamic>.from(await _send('GET', '/advisor', query: {
        'capital': capital.toStringAsFixed(0),
        'risk_pct': riskPct.toString(),
      }));

  Future<Map<String, dynamic>> stocks({
    String? search,
    String? sector,
    String? action,
    String? trend,
    String? sort,
    int page = 1,
    int pageSize = 20,
    double? minTech,
    int? minVolume,
  }) async {
    final q = <String, String>{'page': '$page', 'page_size': '$pageSize', 'sort': sort ?? 'score_desc'};
    if (search != null && search.trim().isNotEmpty) q['search'] = search.trim();
    if (sector != null && sector.isNotEmpty) q['sector'] = sector;
    if (action != null && action.isNotEmpty) q['action'] = action;
    if (trend != null && trend.isNotEmpty) q['trend'] = trend;
    if (minTech != null) q['min_tech'] = '$minTech';
    if (minVolume != null) q['min_volume'] = '$minVolume';
    return Map<String, dynamic>.from(await _send('GET', '/stocks', query: q));
  }

  Future<Map<String, dynamic>> opportunities({int horizon = 5, int limit = 60}) async =>
      Map<String, dynamic>.from(
        await _send('GET', '/opportunities', query: {'horizon': '$horizon', 'limit': '$limit'}),
      );

  Future<Map<String, dynamic>> opportunity(String symbol) async =>
      Map<String, dynamic>.from(await _send('GET', '/opportunities/$symbol'));

  Future<Map<String, dynamic>> opportunityHistory({required String date, int horizon = 5}) async =>
      Map<String, dynamic>.from(
        await _send('GET', '/opportunities/history', query: {'date': date, 'horizon': '$horizon'}),
      );

  Future<Map<String, dynamic>> opportunityForwardStatus() async =>
      Map<String, dynamic>.from(await _send('GET', '/opportunities/forward/status'));

  Future<Map<String, dynamic>> opportunityForwardReport({int horizon = 5}) async =>
      Map<String, dynamic>.from(
        await _send('GET', '/opportunities/forward/report', query: {'horizon': '$horizon'}),
      );

  Future<Map<String, dynamic>> opportunityForwardRanking({int horizon = 5, int limit = 60}) async =>
      Map<String, dynamic>.from(
        await _send('GET', '/opportunities/forward/ranking', query: {'horizon': '$horizon', 'limit': '$limit'}),
      );

  Future<Map<String, dynamic>> opportunityForwardSymbol(String symbol) async =>
      Map<String, dynamic>.from(await _send('GET', '/opportunities/forward/$symbol'));

  Future<Map<String, dynamic>> stock(String symbol) async =>
      Map<String, dynamic>.from(await _send('GET', '/stocks/$symbol'));

  Future<List<dynamic>> sectors() async {
    final d = await _send('GET', '/sectors');
    return d['items'] as List<dynamic>;
  }

  Future<Map<String, dynamic>> signals({String? action, int limit = 50}) async {
    final q = <String, String>{'limit': '$limit'};
    if (action != null) q['action'] = action;
    return Map<String, dynamic>.from(await _send('GET', '/signals', query: q));
  }

  Future<Map<String, dynamic>> watchlist() async => Map<String, dynamic>.from(await _send('GET', '/watchlist'));

  Future<bool> toggleWatchlist(String symbol) async {
    final list = await watchlist();
    final has = (list['items'] as List).any((i) => i['symbol'] == symbol);
    if (has) {
      await _send('DELETE', '/watchlist/$symbol');
      return false;
    }
    await _send('POST', '/watchlist/$symbol');
    return true;
  }

  Future<Map<String, dynamic>> portfolio() async => Map<String, dynamic>.from(await _send('GET', '/portfolio'));

  Future<Map<String, dynamic>> trade(String symbol, String side, double qty, {double? price}) async =>
      Map<String, dynamic>.from(await _send('POST', '/portfolio/trade', body: {
        'symbol': symbol,
        'side': side,
        'quantity': qty,
        'price': ?price,
      }));

  Future<Map<String, dynamic>> resetPortfolio() async => Map<String, dynamic>.from(await _send('POST', '/portfolio/reset'));

  Future<Map<String, dynamic>> backtest(Map<String, dynamic> payload) async =>
      Map<String, dynamic>.from(await _send('POST', '/backtest', body: payload));

  Future<List<dynamic>> backtestHistory() async {
    final d = await _send('GET', '/backtests');
    return d['items'] as List<dynamic>;
  }

  Future<Map<String, dynamic>> notifications() async => Map<String, dynamic>.from(await _send('GET', '/notifications'));

  Future<void> readNotification(int id) async => _send('POST', '/notifications/$id/read');

  Future<void> readAllNotifications() async => _send('POST', '/notifications/read-all');

  Future<Map<String, dynamic>> alertSettings() async => Map<String, dynamic>.from(await _send('GET', '/alerts/settings'));

  Future<Map<String, dynamic>> saveAlertSettings(Map<String, dynamic> payload) async =>
      Map<String, dynamic>.from(await _send('PUT', '/alerts/settings', body: payload));

  Future<Map<String, dynamic>> config() async => Map<String, dynamic>.from(await _send('GET', '/settings/config'));

  Future<Map<String, dynamic>> saveConfig(Map<String, dynamic> payload) async =>
      Map<String, dynamic>.from(await _send('PUT', '/settings/config', body: payload));

  Future<Map<String, dynamic>> refresh() async => Map<String, dynamic>.from(await _send('POST', '/admin/refresh'));
}
