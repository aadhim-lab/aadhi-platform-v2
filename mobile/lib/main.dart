import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';

const apiBaseUrl = String.fromEnvironment('API_BASE_URL', defaultValue: 'not set');

void main() => runApp(const ReceiptApp());

class ReceiptApp extends StatelessWidget {
  const ReceiptApp({super.key});
  @override
  Widget build(BuildContext context) => MaterialApp(
        title: 'Receipt Capture',
        theme: ThemeData(useMaterial3: true, colorSchemeSeed: Colors.indigo),
        home: const CaptureScreen(),
      );
}

class CaptureScreen extends StatefulWidget {
  const CaptureScreen({super.key});
  @override
  State<CaptureScreen> createState() => _CaptureScreenState();
}

class _CaptureScreenState extends State<CaptureScreen> {
  String? _path;
  Future<void> _capture() async {
    final photo = await ImagePicker().pickImage(source: ImageSource.camera, maxWidth: 1600, imageQuality: 80);
    if (photo != null) setState(() => _path = photo.path);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Receipt Capture')),
        body: Center(child: Text(_path == null ? 'Backend: $apiBaseUrl' : 'Captured: $_path')),
        floatingActionButton: FloatingActionButton.extended(
            onPressed: _capture, icon: const Icon(Icons.camera_alt), label: const Text('Take photo')),
      );
}
