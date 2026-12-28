-- Персональные квоты
-- SELECT
--     u.username,
--     u.role,
--     d.usage_date,
--     d.message_count
-- FROM daily_message_usage d
-- JOIN users u ON u.user_id = d.user_id
-- ORDER BY d.usage_date DESC, u.username;

-- Общая квота
-- SELECT *
-- FROM daily_guest_usage
-- ORDER BY usage_date DESC;

-- Генерация названий диалогов
-- SELECT
--     u.username,
--     d.name,
--     d.title_generation_used,
--     d.active
-- FROM dialogues d
-- JOIN users u ON u.user_id = d.user_id
-- ORDER BY d.updated_at DESC;


-- Если ты работаешь с отдельной тестовой базой и в ней нет записей за вчерашний день, можно временно перенести сегодняшние записи на вчера
-- BEGIN;

-- UPDATE daily_message_usage
-- SET usage_date = usage_date - 1
-- WHERE usage_date = (NOW() AT TIME ZONE 'Europe/Moscow')::date;

-- UPDATE daily_guest_usage
-- SET usage_date = usage_date - 1
-- WHERE usage_date = (NOW() AT TIME ZONE 'Europe/Moscow')::date;

-- COMMIT;
