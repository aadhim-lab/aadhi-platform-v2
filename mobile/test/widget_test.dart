import 'package:flutter_test/flutter_test.dart';
import 'package:receipt_capture/main.dart';

void main() {
  testWidgets('shows the capture button', (tester) async {
    await tester.pumpWidget(const ReceiptApp());
    expect(find.text('Take photo'), findsOneWidget);
  });
}
