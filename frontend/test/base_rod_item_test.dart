import 'package:flutter_test/flutter_test.dart';
import 'package:production_app/models.dart';

void main() {
  group('BaseRodItem', () {
    test('serialises whole boxes as boxes and used', () {
      final it = BaseRodItem(defaultType: '7.65*80 310PD 0Cu Base rod', defaultBatch: 'L-0412');
      it.boxes.text = '10';
      final json = it.toJson();
      expect(json['type'], '7.65*80 310PD 0Cu Base rod');
      expect(json['batch'], 'L-0412');
      expect(json['boxes'], 10);
      expect(json['used'], 10);
    });

    test('round trips through JSON', () {
      final it = BaseRodItem.fromJson({'type': 'A', 'batch': 'B', 'boxes': 4});
      expect(it.boxCount, 4);
      expect(it.toJson()['batch'], 'B');
    });

    test('empty or invalid boxes count as zero', () {
      final it = BaseRodItem(defaultType: 'A');
      expect(it.boxCount, 0);
      it.boxes.text = '2.5';
      expect(it.boxCount, 0);
    });
  });

  test('PurchaseOrder exposes base rods through allowed_materials', () {
    final po = PurchaseOrder.fromJson({
      'mo_number': '2612/200',
      'allowed_materials': {
        'base_rod': [
          {'material_id': null, 'product_name': '7.65*80 310PD 0Cu Base rod'},
        ],
        'paper': [
          {'material_id': 3, 'product_name': 'Plug wrap'},
        ],
      },
    });
    expect((po.allowedMaterials!['base_rod'] as List).length, 1);
  });
}
