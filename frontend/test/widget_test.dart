import 'dart:async';
import 'dart:convert';

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:provider/provider.dart';

import 'package:egx_intelligence/core/api.dart';
import 'package:egx_intelligence/core/format.dart';
import 'package:egx_intelligence/core/smooth_scroll.dart';
import 'package:egx_intelligence/core/theme.dart';
import 'package:egx_intelligence/pages/portfolio_page.dart';
import 'package:egx_intelligence/state/app_state.dart';
import 'package:egx_intelligence/widgets/common.dart';
import 'package:egx_intelligence/widgets/trade_dialog.dart';

class _FakeApiClient extends ApiClient {
  _FakeApiClient({
    required this.handler,
    super.apiToken = 'test-token',
  }) : super(
          baseUrl: 'http://127.0.0.1:8000/api',
          client: MockClient(handler),
        );

  final Future<http.Response> Function(http.Request request) handler;
}

http.Response _jsonResponse(Object body, {int status = 200}) {
  return http.Response(
    jsonEncode(body),
    status,
    headers: {'content-type': 'application/json; charset=utf-8'},
  );
}

Map<String, dynamic> _samplePortfolio() => {
  'equity': 1000000.0,
  'cash': 990000.0,
  'start_cash': 1000000.0,
  'market_value': 10000.0,
  'cost_basis': 10000.0,
  'unrealized_pnl': 0.0,
  'realized_pnl': 0.0,
  'return_pct': 0.0,
  'total_pnl': 0.0,
  'positions': [
    {
      'symbol': 'COMI',
      'name_ar': 'البنك التجاري الدولي',
      'quantity': 100,
      'avg_price': 100.0,
      'cost_basis': 10000.0,
      'current_price': 100.0,
      'market_value': 10000.0,
      'unrealized_pnl': 0.0,
      'pnl_pct': 0.0,
      'weight_pct': 1.0,
      'realized_pnl': 0.0,
    },
  ],
  'transactions': [
    {
      'side': 'BUY',
      'symbol': 'COMI',
      'quantity': 100,
      'price': 100.0,
      'fee': 15.0,
      'realized_pnl': 0.0,
      'executed_at': '2026-12-06T10:00:00Z',
    },
  ],
  'note_ar': 'محفظة افتراضية',
};

void main() {
  testWidgets('action chip renders Arabic label and direction', (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: buildTheme(),
        home: const Scaffold(body: Center(child: ActionChipView(action: 'BUY'))),
      ),
    );
    await tester.pump();
    expect(find.text('شراء'), findsOneWidget);
    expect(find.byIcon(Icons.trending_up), findsOneWidget);
  });

  test('format helpers render Arabic-friendly numbers', () {
    expect(pct(2.345), '+2.35%');
    expect(pct(-1.2), '-1.20%');
    expect(score(61.24), '61.2');
    expect(money(1234.5), '1,234.50');
    expect(dateLabel('2026-12-05T10:00:00Z'), contains('ديسمبر'));
  });

  testWidgets('SmoothScrollView disposes cleanly without prior scroll or ancestor lookup error', (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: buildTheme(),
        home: const Scaffold(
          body: SmoothScrollView(
            storageKey: 'test_unscrolled',
            child: SizedBox(height: 2000, child: Text('Content')),
          ),
        ),
      ),
    );
    await tester.pump();

    // Replace widget without ever triggering mouse-wheel scrolling.
    await tester.pumpWidget(
      MaterialApp(
        theme: buildTheme(),
        home: const Scaffold(body: Text('Replaced')),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Replaced'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('SmoothScrollView handles repeated navigation, active wheel ticker, and external controller ownership', (WidgetTester tester) async {
    final externalController = ScrollController();
    addTearDown(externalController.dispose);

    for (var i = 0; i < 4; i++) {
      await tester.pumpWidget(
        MaterialApp(
          theme: buildTheme(),
          home: Scaffold(
            body: SmoothScrollView(
              key: ValueKey('page_$i'),
              controller: i.isEven ? null : externalController,
              child: const SizedBox(height: 2500, child: Text('Scrollable')),
            ),
          ),
        ),
      );
      await tester.pump();

      // Trigger mouse-wheel smooth scrolling so ticker is active during swap.
      final center = tester.getCenter(find.text('Scrollable'));
      final event = PointerScrollEvent(
        position: center,
        scrollDelta: const Offset(0, 120),
      );
      tester.binding.handlePointerEvent(event);
      await tester.pump(const Duration(milliseconds: 16));
    }

    await tester.pumpWidget(
      MaterialApp(
        theme: buildTheme(),
        home: const Scaffold(body: Text('Done')),
      ),
    );
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    // External controller must still be usable (not disposed by child).
    expect(() => externalController.hasClients, returnsNormally);
  });

  test('ApiClient refresh sends X-API-Key when configured and handles 401 on missing/invalid key', () async {
    String? seenHeader;
    final validApi = _FakeApiClient(
      apiToken: 'valid-secret',
      handler: (req) async {
        seenHeader = req.headers['X-API-Key'];
        if (req.url.path.endsWith('/admin/refresh') && seenHeader == 'valid-secret') {
          return _jsonResponse({'result': {'ok': true}, 'dashboard': {'counts': {}}});
        }
        return _jsonResponse({'detail': 'Unauthorized'}, status: 401);
      },
    );

    final ok = await validApi.refresh();
    expect(seenHeader, 'valid-secret');
    expect(ok['result']['ok'], isTrue);

    final missingApi = _FakeApiClient(
      apiToken: '',
      handler: (req) async {
        expect(req.headers.containsKey('X-API-Key'), isFalse);
        return _jsonResponse({'detail': 'Unauthorized'}, status: 401);
      },
    );
    await expectLater(
      missingApi.refresh(),
      throwsA(
        isA<ApiException>()
            .having((e) => e.statusCode, 'statusCode', 401)
            .having((e) => e.message, 'message', contains('API_TOKEN')),
      ),
    );

    final wrongApi = _FakeApiClient(
      apiToken: 'wrong-secret',
      handler: (req) async {
        expect(req.headers['X-API-Key'], 'wrong-secret');
        return _jsonResponse({'detail': 'Unauthorized'}, status: 401);
      },
    );
    await expectLater(
      wrongApi.refresh(),
      throwsA(
        isA<ApiException>()
            .having((e) => e.statusCode, 'statusCode', 401)
            .having((e) => e.message, 'message', isNot(contains('wrong-secret'))),
      ),
    );
  });

  test('AppState handles 401 refresh error and ignores late async completion after dispose', () async {
    final refreshCompleter = Completer<http.Response>();
    final api = _FakeApiClient(
      apiToken: 'bad',
      handler: (req) async {
        if (req.url.path.endsWith('/admin/refresh')) {
          return refreshCompleter.future;
        }
        return _jsonResponse({'items': [], 'unread': 0});
      },
    );
    final state = AppState(api);
    final future = state.refreshMarket();
    expect(state.refreshing, isTrue);

    state.dispose();
    refreshCompleter.complete(_jsonResponse({'detail': 'Unauthorized'}, status: 401));
    await expectLater(future, throwsA(isA<ApiException>().having((e) => e.statusCode, 'statusCode', 401)));
    expect(state.refreshing, isFalse);
  });

  testWidgets('Portfolio navigation, simulated purchase flow, and async disposal safety', (WidgetTester tester) async {
    final portfolioCompleter = Completer<http.Response>();
    var tradedSymbol = '';
    var tradedSide = '';
    var tradedQty = 0.0;
    var portfolioCalls = 0;

    final api = _FakeApiClient(
      apiToken: 'valid-secret',
      handler: (req) async {
        if (req.url.path.endsWith('/meta')) {
          return _jsonResponse({'demo_mode': true});
        }
        if (req.url.path.endsWith('/dashboard')) {
          return _jsonResponse({'counts': {}, 'indices': [], 'best_opportunities': [], 'recent_signals': [], 'watchlist': [], 'market': {}, 'movers': {}, 'meta': {}});
        }
        if (req.url.path.endsWith('/notifications')) {
          return _jsonResponse({'items': [], 'unread': 0});
        }
        if (req.url.path.endsWith('/portfolio/trade')) {
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          tradedSymbol = body['symbol'] as String;
          tradedSide = body['side'] as String;
          tradedQty = (body['quantity'] as num).toDouble();
          return _jsonResponse({
            'transaction': {'price': 102.5, 'symbol': tradedSymbol, 'side': tradedSide, 'quantity': tradedQty},
            'portfolio': _samplePortfolio(),
          });
        }
        if (req.url.path.endsWith('/portfolio')) {
          portfolioCalls++;
          if (portfolioCalls == 1) {
            return portfolioCompleter.future;
          }
          return _jsonResponse(_samplePortfolio());
        }
        return _jsonResponse({});
      },
    );

    final appState = AppState(api);
    addTearDown(appState.dispose);

    // 1) Navigate to PortfolioPage, then dispose while first request is still pending.
    await tester.pumpWidget(
      ChangeNotifierProvider<AppState>.value(
        value: appState,
        child: MaterialApp(
          theme: buildTheme(),
          home: const Scaffold(body: PortfolioPage()),
        ),
      ),
    );
    await tester.pump();
    await tester.pumpWidget(
      ChangeNotifierProvider<AppState>.value(
        value: appState,
        child: MaterialApp(
          theme: buildTheme(),
          home: const Scaffold(body: Text('Away')),
        ),
      ),
    );
    portfolioCompleter.complete(_jsonResponse(_samplePortfolio()));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);

    // 2) Re-enter PortfolioPage, verify positions load, and execute simulated BUY dialog.
    await tester.pumpWidget(
      ChangeNotifierProvider<AppState>.value(
        value: appState,
        child: MaterialApp(
          theme: buildTheme(),
          home: const Scaffold(body: PortfolioPage()),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('COMI'), findsWidgets);

    await tester.tap(find.text('صفقة جديدة'));
    await tester.pumpAndSettle();
    expect(find.text('صفقة افتراضية جديدة'), findsOneWidget);

    await tester.enterText(find.widgetWithText(TextField, 'رمز السهم'), 'COMI');
    await tester.enterText(find.widgetWithText(TextField, 'الكمية'), '25');
    await tester.tap(find.text('تنفيذ'));
    await tester.pumpAndSettle();

    expect(tradedSymbol, 'COMI');
    expect(tradedSide, 'BUY');
    expect(tradedQty, 25.0);
    expect(tester.takeException(), isNull);

    // 3) Dispose TradeDialog mid-flight while trade request is still pending.
    final pendingTrade = Completer<http.Response>();
    final slowApi = _FakeApiClient(
      apiToken: 'valid-secret',
      handler: (req) async {
        if (req.url.path.endsWith('/portfolio/trade')) {
          return pendingTrade.future;
        }
        return _jsonResponse({});
      },
    );
    await tester.pumpWidget(
      MaterialApp(
        theme: buildTheme(),
        home: Scaffold(
          body: Builder(
            builder: (ctx) => FilledButton(
              onPressed: () => showTradeDialog(ctx, slowApi, symbol: 'COMI'),
              child: const Text('Open'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('تنفيذ'));
    await tester.pump();

    // Unmount everything while trade request is in-flight, then fail the request.
    await tester.pumpWidget(MaterialApp(theme: buildTheme(), home: const Scaffold(body: SizedBox())));
    pendingTrade.complete(_jsonResponse({'detail': 'Unauthorized'}, status: 401));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });
}
