#!/usr/bin/env bash
# I10-T02：压测后数据完整性与库体积快照
set -euo pipefail
DB=shop_i10_perf
mariadb --defaults-extra-file="${HOME}/srv/shop/shared/backup.cnf" -N -B "$DB" <<'SQL'
SELECT 'orders', COUNT(*) FROM orders_order;
SELECT 'items', COUNT(*) FROM orders_order_item;
SELECT 'paid_orders', COUNT(*) FROM orders_order WHERE status='paid';
SELECT 'payment_success', COUNT(*) FROM payments_attempt WHERE result='success';
SELECT 'sku_bad_reserved', COUNT(*) FROM catalog_sku WHERE stock_reserved > stock_total;
SELECT 'dup_order_no', COUNT(*) - COUNT(DISTINCT order_no) FROM orders_order;
SELECT 'products', COUNT(*) FROM catalog_product;
SELECT 'skus', COUNT(*) FROM catalog_sku;
SQL
mariadb --defaults-extra-file="${HOME}/srv/shop/shared/backup.cnf" -N -B -e \
  "SELECT 'db_mb', ROUND(SUM(data_length+index_length)/1048576,1) FROM information_schema.tables WHERE table_schema='${DB}'"
