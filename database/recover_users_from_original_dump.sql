-- PEMULIHAN TABEL USERS TerraRosa Kost

-- Jalankan setelah cadangan database dibuat. Hanya tabel users dan enam relasinya yang diubah sementara.

-- Data users diambil dari db_dkost (3).sql: 9 akun awal (ID 1-9).

SET FOREIGN_KEY_CHECKS=0;

ALTER TABLE `checkouts` DROP FOREIGN KEY `checkouts_user_id_foreign`;

ALTER TABLE `keluhans` DROP FOREIGN KEY `keluhans_user_id_foreign`;

ALTER TABLE `notifications` DROP FOREIGN KEY `notifications_user_id_foreign`;

ALTER TABLE `pembayarans` DROP FOREIGN KEY `pembayarans_user_id_foreign`;

ALTER TABLE `pemesanans` DROP FOREIGN KEY `pemesanans_user_id_foreign`;

ALTER TABLE `ratings` DROP FOREIGN KEY `ratings_user_id_foreign`;

DROP TABLE IF EXISTS `users`;

CREATE TABLE `users` (
  `id` bigint(20) UNSIGNED NOT NULL AUTO_INCREMENT,
  `name` varchar(255) NOT NULL,
  `email` varchar(255) NOT NULL,
  `password` varchar(255) NOT NULL,
  `role` varchar(255) NOT NULL DEFAULT 'penyewa',
  `nik` varchar(255) DEFAULT NULL,
  `no_hp` varchar(255) DEFAULT NULL,
  `ktp_path` varchar(500) DEFAULT NULL,
  `email_verified_at` timestamp NULL DEFAULT NULL,
  `remember_token` varchar(100) DEFAULT NULL,
  `created_at` timestamp NULL DEFAULT NULL,
  `updated_at` timestamp NULL DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `users_email_unique` (`email`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT INTO `users` (`email_verified_at`, `id`, `name`, `email`, `password`, `role`, `nik`, `no_hp`, `remember_token`, `created_at`, `updated_at`) VALUES
(NULL, 1, 'David Hermanus (Admin)', 'admin@dkost.com', '$2y$12$lkEFbXyr0l/.IYpKZtIAKe4mElcJItNQbwFcXodXb3lSuFBDitNui', 'admin', NULL, '081234567890', NULL, '2025-12-12 00:50:29', '2025-12-12 00:50:29'),
(NULL, 2, 'Salmun Yuhade (Penyewa)', 'penyewa@dkost.com', '$2y$12$8PYTOACBfUg/P3AzBhxEaeN14OHF4HwSVyGeBGkU6WJZB.WwuFp3m', 'penyewa', NULL, '08987654321', NULL, '2025-12-12 00:50:30', '2025-12-12 00:50:30'),
('2025-12-12 00:50:30', 3, 'Dr. Finn Jakubowski Sr.', 'freddy57@example.net', '$2y$12$eth55TPM1mtFrzosamrZtue3SlLYas4JaSoHm1wMV.a2gVxYK8FE.', 'penyewa', NULL, NULL, 'XTacLBmyQz', '2025-12-12 00:50:31', '2025-12-12 00:50:31'),
('2025-12-12 00:50:31', 4, 'Vicente Klein', 'shana87@example.net', '$2y$12$eth55TPM1mtFrzosamrZtue3SlLYas4JaSoHm1wMV.a2gVxYK8FE.', 'penyewa', NULL, NULL, 'OmiAnOsTUl', '2025-12-12 00:50:31', '2025-12-12 00:50:31'),
('2025-12-12 00:50:31', 5, 'Alayna Kessler', 'kstiedemann@example.org', '$2y$12$eth55TPM1mtFrzosamrZtue3SlLYas4JaSoHm1wMV.a2gVxYK8FE.', 'penyewa', NULL, NULL, 'GWlWMa6G2J', '2025-12-12 00:50:31', '2025-12-12 00:50:31'),
('2025-12-12 00:50:31', 6, 'Virgie Hegmann', 'vince44@example.org', '$2y$12$eth55TPM1mtFrzosamrZtue3SlLYas4JaSoHm1wMV.a2gVxYK8FE.', 'penyewa', NULL, NULL, 'E3pVGY4iYI', '2025-12-12 00:50:31', '2025-12-12 00:50:31'),
('2025-12-12 00:50:31', 7, 'Prof. Lucius Wyman', 'morissette.lorena@example.net', '$2y$12$eth55TPM1mtFrzosamrZtue3SlLYas4JaSoHm1wMV.a2gVxYK8FE.', 'penyewa', NULL, NULL, '1KOKXY8x6C', '2025-12-12 00:50:31', '2025-12-12 00:50:31'),
(NULL, 8, 'Cheryl Stephanie', 'cheryl@gmail.com', '$2y$12$qgbZ6zjyVpNT4J0BTmprwuEroyFOjFzamzZdKJczKLCRBr93wGRxi', 'penyewa', NULL, '08999801472', NULL, '2025-12-12 00:53:56', '2025-12-12 00:53:56'),
(NULL, 9, 'Reynhard Zhong', 'almet@gmail.com', '$2y$12$doEK8Rj6E7EBqBoj6yo06elE/r8UJRw2TWwLAraVBGt8h5pTDAko2', 'penyewa', NULL, '08123456789', NULL, '2025-12-12 22:55:56', '2025-12-12 22:55:56');

ALTER TABLE `checkouts` ADD CONSTRAINT `checkouts_user_id_foreign` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE ON UPDATE RESTRICT;

ALTER TABLE `keluhans` ADD CONSTRAINT `keluhans_user_id_foreign` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE ON UPDATE RESTRICT;

ALTER TABLE `notifications` ADD CONSTRAINT `notifications_user_id_foreign` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE ON UPDATE RESTRICT;

ALTER TABLE `pembayarans` ADD CONSTRAINT `pembayarans_user_id_foreign` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE ON UPDATE RESTRICT;

ALTER TABLE `pemesanans` ADD CONSTRAINT `pemesanans_user_id_foreign` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE ON UPDATE RESTRICT;

ALTER TABLE `ratings` ADD CONSTRAINT `ratings_user_id_foreign` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE ON UPDATE RESTRICT;

SET FOREIGN_KEY_CHECKS=1;
