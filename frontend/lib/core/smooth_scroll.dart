import 'dart:math' as math;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';

/// Consistent physics on every platform and a scrollbar-friendly setup.
/// Mouse wheel input is animated by [SmoothScrollView]; this behavior keeps
/// drag scrolling and the desktop scrollbar working with the same physics.
class SmoothScrollBehavior extends MaterialScrollBehavior {
  const SmoothScrollBehavior();

  @override
  ScrollPhysics getScrollPhysics(BuildContext context) =>
      const ClampingScrollPhysics();
}

/// A scroll view whose mouse-wheel input is eased into position instead of
/// jumping a full notch per event. Touch drag, trackpad gestures, keyboard
/// and scrollbar keep working natively.
class SmoothScrollView extends StatefulWidget {
  const SmoothScrollView({
    super.key,
    required this.child,
    this.padding = EdgeInsets.zero,
    this.storageKey,
    this.controller,
    this.physics,
  });

  final Widget child;
  final EdgeInsetsGeometry padding;
  final String? storageKey;
  final ScrollController? controller;
  final ScrollPhysics? physics;

  @override
  State<SmoothScrollView> createState() => _SmoothScrollViewState();
}

class _SmoothScrollViewState extends State<SmoothScrollView>
    with SingleTickerProviderStateMixin {
  late bool _ownsController;
  late ScrollController _controller;
  late final Ticker _ticker;
  bool _disposed = false;

  double _target = 0;
  double _lastElapsedSeconds = 0;
  static const double _settle = 0.4;

  @override
  void initState() {
    super.initState();
    _ownsController = widget.controller == null;
    _controller = widget.controller ?? ScrollController();
    // Create the ticker eagerly while mounted so dispose() never triggers
    // lazy TickerMode ancestor lookups on a deactivated BuildContext.
    _ticker = createTicker(_tick);
  }

  @override
  void didUpdateWidget(covariant SmoothScrollView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.controller != oldWidget.controller) {
      if (_ticker.isActive) {
        _ticker.stop(canceled: true);
      }
      if (_ownsController) {
        _controller.dispose();
      }
      _ownsController = widget.controller == null;
      _controller = widget.controller ?? ScrollController();
    }
  }

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    if (_ticker.isActive) {
      _ticker.stop(canceled: true);
    }
    _ticker.dispose();
    if (_ownsController) {
      _controller.dispose();
    }
    super.dispose();
  }

  ScrollPosition? get _position =>
      !_disposed && _controller.hasClients ? _controller.position : null;

  void _syncTarget() {
    if (!mounted || _disposed) return;
    final pos = _position;
    if (pos == null) return;
    if (_ticker.isActive) {
      _ticker.stop();
    }
    _target = pos.pixels;
  }

  void _onPointerSignal(PointerSignalEvent event) {
    if (!mounted || _disposed) return;
    if (event is! PointerScrollEvent || event.scrollDelta.dy == 0) return;
    // The content listener sits inside the Scrollable, so it is hit-tested
    // before the Scrollable's own wheel handler. Registering here wins the
    // pointer-signal resolver and suppresses the native per-notch jump.
    GestureBinding.instance.pointerSignalResolver.register(
      event,
      _resolveWheel,
    );
  }

  void _resolveWheel(PointerSignalEvent event) {
    if (!mounted || _disposed) return;
    if (event is! PointerScrollEvent) return;
    final pos = _position;
    if (pos == null || !pos.hasContentDimensions) return;
    final dy = event.scrollDelta.dy;
    if (dy == 0) return;

    if (!_ticker.isActive) {
      _target = pos.pixels;
      _lastElapsedSeconds = 0;
    }
    _target = (_target + dy).clamp(pos.minScrollExtent, pos.maxScrollExtent);
    if ((_target - pos.pixels).abs() < _settle) {
      _target = pos.pixels;
      return;
    }
    if (!_ticker.isActive) _ticker.start();
  }

  void _tick(Duration elapsed) {
    if (!mounted || _disposed) {
      if (_ticker.isActive) {
        _ticker.stop(canceled: true);
      }
      return;
    }
    final pos = _position;
    if (pos == null) {
      _ticker.stop();
      return;
    }
    final seconds = elapsed.inMicroseconds / Duration.microsecondsPerSecond;
    final dt = (seconds - _lastElapsedSeconds).clamp(0.0, 0.05);
    _lastElapsedSeconds = seconds;

    // Frame-rate independent exponential approach: ~16/s feels fluid without lag.
    final factor = 1 - math.exp(-16.0 * dt);
    final current = pos.pixels;
    var next = current + (_target - current) * factor;
    if ((_target - next).abs() < _settle) next = _target;
    if (next != current) {
      _controller.jumpTo(next.clamp(pos.minScrollExtent, pos.maxScrollExtent));
    }
    if ((_target - next).abs() < _settle) _ticker.stop();
  }

  @override
  Widget build(BuildContext context) {
    return NotificationListener<ScrollStartNotification>(
      onNotification: (notification) {
        if (notification.dragDetails != null) _syncTarget();
        return false;
      },
      child: SingleChildScrollView(
        key: widget.storageKey == null
            ? null
            : PageStorageKey<String>(widget.storageKey!),
        controller: _controller,
        physics: widget.physics,
        child: Listener(
          behavior: HitTestBehavior.opaque,
          onPointerDown: (_) => _syncTarget(),
          onPointerSignal: _onPointerSignal,
          child: Padding(padding: widget.padding, child: widget.child),
        ),
      ),
    );
  }
}
