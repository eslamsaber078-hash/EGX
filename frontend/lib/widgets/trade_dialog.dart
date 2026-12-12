import 'package:flutter/material.dart';

import '../core/api.dart';
import '../core/format.dart';
import '../core/theme.dart';

Future<bool?> showTradeDialog(
  BuildContext context,
  ApiClient api, {
  String? symbol,
  double? price,
  double? quantity,
  String side = 'BUY',
}) {
  return showDialog<bool>(
    context: context,
    builder: (_) => _TradeDialog(
      api: api,
      symbol: symbol,
      price: price,
      quantity: quantity,
      side: side,
    ),
  );
}

class _TradeDialog extends StatefulWidget {
  const _TradeDialog({
    required this.api,
    this.symbol,
    this.price,
    this.quantity,
    required this.side,
  });

  final ApiClient api;
  final String? symbol;
  final double? price;
  final double? quantity;
  final String side;

  @override
  State<_TradeDialog> createState() => _TradeDialogState();
}

class _TradeDialogState extends State<_TradeDialog> {
  late final TextEditingController _symbolController;
  late final TextEditingController _qtyController;
  late final TextEditingController _priceController;
  late String _selectedSide;
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _symbolController = TextEditingController(text: widget.symbol ?? '');
    _qtyController = TextEditingController(
      text: widget.quantity == null ? '10' : widget.quantity!.toStringAsFixed(0),
    );
    _priceController = TextEditingController(
      text: widget.price == null ? '' : widget.price!.toStringAsFixed(2),
    );
    _selectedSide = widget.side;
  }

  @override
  void dispose() {
    _symbolController.dispose();
    _qtyController.dispose();
    _priceController.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final qty = double.tryParse(_qtyController.text.trim());
    final p = _priceController.text.trim().isEmpty
        ? null
        : double.tryParse(_priceController.text.trim());
    if (_symbolController.text.trim().isEmpty || qty == null || qty <= 0) {
      setState(() => _error = 'أدخل رمز سهم صحيحًا وكمية أكبر من صفر.');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final res = await widget.api.trade(
        _symbolController.text.trim().toUpperCase(),
        _selectedSide,
        qty,
        price: p,
      );
      if (!mounted) return;
      final tx = res['transaction'] as Map?;
      final messenger = ScaffoldMessenger.maybeOf(context);
      Navigator.of(context).pop(true);
      messenger?.showSnackBar(
        SnackBar(
          content: Text(
            'تم تنفيذ ${_selectedSide == 'BUY' ? 'الشراء' : 'البيع'} الافتراضي بسعر ${money((tx?['price'] as num?)?.toDouble())} ج.م.',
          ),
        ),
      );
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _error = e.toString();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      backgroundColor: AppColors.surface,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(18),
        side: const BorderSide(color: AppColors.border),
      ),
      title: const Text(
        'صفقة افتراضية جديدة',
        style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700),
      ),
      content: SizedBox(
        width: 380,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'هذه محفظة تجريبية للتعلم فقط — لا يتم إرسال أي أمر إلى وسيطك.',
              style: TextStyle(fontSize: 11.5, color: AppColors.muted, height: 1.5),
            ),
            const SizedBox(height: 14),
            SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'BUY', label: Text('شراء'), icon: Icon(Icons.add, size: 16)),
                ButtonSegment(value: 'SELL', label: Text('بيع'), icon: Icon(Icons.remove, size: 16)),
              ],
              selected: {_selectedSide},
              onSelectionChanged: _saving ? null : (v) => setState(() => _selectedSide = v.first),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: _symbolController,
              enabled: widget.symbol == null && !_saving,
              textCapitalization: TextCapitalization.characters,
              decoration: const InputDecoration(labelText: 'رمز السهم', hintText: 'COMI'),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: _qtyController,
              enabled: !_saving,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: const InputDecoration(labelText: 'الكمية'),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: _priceController,
              enabled: !_saving,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: const InputDecoration(labelText: 'السعر (اختياري)', hintText: 'آخر سعر إغلاق'),
            ),
            if (_error != null) ...[
              const SizedBox(height: 10),
              Text(_error!, style: const TextStyle(color: AppColors.red, fontSize: 12)),
            ],
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.of(context).pop(false),
          child: const Text('إلغاء'),
        ),
        FilledButton(
          onPressed: _saving ? null : _submit,
          child: _saving
              ? const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(strokeWidth: 2, color: Colors.black),
                )
              : const Text('تنفيذ'),
        ),
      ],
    );
  }
}
