export const CATEGORY_LABELS = {
  happy_path: 'Успішний сценарій',
  missing_field: 'Відсутнє поле',
  invalid_type: 'Невірний тип',
  boundary: 'Гранична межа',
  auth: 'Авторизація',
  not_found: 'Не знайдено',
  extra_field: 'Зайве поле',
  enum: 'Поза enum',
  format: 'Формат',
  business_rule: 'Бізнес-правило',
  state: 'Стан ресурсу',
}

export const DEFECT_CLASSES = {
  D1: 'Збій сервера (5xx)',
  D2: 'Невідповідність схемі',
  D3: 'Хибне приймання',
  D4: 'Порушення бізнес-правила',
  D5: 'Порушення стану',
  D6: 'Documentation drift',
  review: 'Потребує перевірки',
  test_issue: 'Некоректні дані тесту',
  flaky: 'Нестабільний',
  blocked: 'Заблоковано setup',
}

export const COVERAGE_LABELS = {
  operation_coverage: 'Операції, %',
  path_coverage: 'Шляхи, %',
  parameter_coverage: 'Параметри, %',
  parameter_value_coverage: 'Значення параметрів, %',
  status_code_coverage: 'Коди відповідей, %',
  status_class_coverage: 'Класи кодів 2xx/4xx, %',
  rule_coverage: 'Правила документації, %',
}

export function categoryLabel(category) {
  return CATEGORY_LABELS[category] ?? category
}
