<template>
  <StepCard :number="5" title="Звіт" :subtitle="`Base URL: ${report.base_url}`">
    <div class="stats">
      <div class="stat">
        <span class="stat__value">{{ report.total }}</span>
        <span class="stat__label">усього</span>
      </div>
      <div class="stat stat--success">
        <span class="stat__value">{{ report.passed }}</span>
        <span class="stat__label">пройдено</span>
      </div>
      <div class="stat stat--danger">
        <span class="stat__value">{{ report.failed }}</span>
        <span class="stat__label">провалено</span>
      </div>
      <div class="stat stat--rate">
        <span class="stat__value">{{ passRate }}%</span>
        <span class="stat__label">успішність</span>
      </div>
    </div>

    <div class="progress">
      <div class="progress__bar" :style="{ width: passRate + '%' }" />
    </div>

    <div class="metric-grid">
      <div v-for="(label, key) in COVERAGE_LABELS" v-show="report.coverage?.[key] !== undefined" :key="key" class="metric">
        <div class="metric__value">{{ report.coverage?.[key] }}</div>
        <div class="metric__label">{{ label }}</div>
      </div>
      <div class="metric">
        <div class="metric__value">{{ report.request_count }}</div>
        <div class="metric__label">HTTP-запитів · {{ report.duration_seconds }} с</div>
      </div>
    </div>

    <div class="inline-controls">
      <a class="btn btn--ghost" :href="api.exportUrl(report.spec_id, 'junit')" target="_blank">JUnit XML</a>
      <a class="btn btn--ghost" :href="api.exportUrl(report.spec_id, 'markdown')" target="_blank">Markdown-звіт</a>
      <a class="btn btn--ghost" :href="api.exportUrl(report.spec_id, 'pytest')" target="_blank">Експорт у pytest</a>
    </div>

    <h3 v-if="report.defects?.length" class="section-title">Дефект-репорти ({{ report.defects.length }})</h3>
    <table v-if="report.defects?.length" class="data-table">
      <tr>
        <th>ID</th>
        <th>Клас</th>
        <th>Ендпоінт</th>
        <th>Очікувано / фактично</th>
        <th>Пункт документації</th>
      </tr>
      <tr v-for="d in report.defects" :key="d.id">
        <td>{{ d.id }}</td>
        <td><span class="defect-badge" :class="`defect-badge--${d.defect_class}`" :title="DEFECT_CLASSES[d.defect_class]">{{ d.defect_class }}</span></td>
        <td><code>{{ d.endpoint }}</code><div class="muted">{{ d.title }}</div></td>
        <td>{{ d.expected }}<div class="muted">{{ d.actual }}</div></td>
        <td class="muted">{{ d.doc_ref }}<details><summary>curl</summary><pre class="detail-block__pre">{{ d.reproduce }}</pre></details></td>
      </tr>
    </table>

    <div v-if="report.ai_summary" class="ai-summary">
      <span class="ai-summary__icon">🧠</span>
      <div>
        <div class="ai-summary__title">AI-аналіз результатів</div>
        <p class="ai-summary__text">{{ report.ai_summary }}</p>
      </div>
    </div>

    <ul class="result-list">
      <li v-for="r in report.results" :key="r.test_case_id" class="result" :class="{ 'result--fail': !r.passed }">
        <button class="result__row" @click="toggle(r.test_case_id)">
          <span class="result__status" :class="r.passed ? 'result__status--pass' : 'result__status--fail'">
            {{ r.passed ? '✓' : '✕' }}
          </span>
          <span class="badge" :class="`badge--${r.category}`">{{ categoryLabel(r.category) }}</span>
          <span v-if="r.defect_class" class="defect-badge" :class="`defect-badge--${r.defect_class}`" :title="DEFECT_CLASSES[r.defect_class]">{{ r.defect_class }}</span>
          <span class="result__name">{{ r.name }}</span>
          <code class="result__url">{{ r.method }} {{ r.request_url }}</code>
          <span class="result__code" :class="r.passed ? 'result__code--pass' : 'result__code--fail'">
            {{ r.actual_status ?? 'ПОМИЛКА' }}
          </span>
          <span class="result__latency">{{ r.latency_ms }} ms</span>
          <span class="result__chevron" :class="{ 'result__chevron--open': expanded.has(r.test_case_id) }">⌄</span>
        </button>

        <div v-if="expanded.has(r.test_case_id)" class="result__details">
          <div class="detail-grid">
            <div>
              <div class="detail-grid__label">Очікувано</div>
              <div class="mono">{{ r.expected_status.join(' / ') || '—' }}</div>
            </div>
            <div>
              <div class="detail-grid__label">Отримано</div>
              <div class="mono">{{ r.actual_status ?? '—' }}</div>
            </div>
            <div>
              <div class="detail-grid__label">Затримка</div>
              <div class="mono">{{ r.latency_ms }} ms</div>
            </div>
          </div>
          <div v-if="r.oracle_messages?.length" class="detail-block">
            <div class="detail-grid__label">Оракул</div>
            <pre class="detail-block__pre">{{ r.oracle_messages.join('\n') }}</pre>
          </div>
          <div v-if="r.doc_ref" class="detail-block">
            <div class="detail-grid__label">Документація</div>
            <pre class="detail-block__pre">{{ r.doc_ref }}</pre>
          </div>
          <div v-if="r.request_body" class="detail-block">
            <div class="detail-grid__label">Тіло запиту</div>
            <pre class="detail-block__pre">{{ formatJson(r.request_body) }}</pre>
          </div>
          <div v-if="r.error" class="detail-block detail-block--error">
            <div class="detail-grid__label">Помилка</div>
            <pre class="detail-block__pre">{{ r.error }}</pre>
          </div>
          <div v-if="r.response_snippet" class="detail-block">
            <div class="detail-grid__label">Відповідь (фрагмент)</div>
            <pre class="detail-block__pre">{{ r.response_snippet }}</pre>
          </div>
        </div>
      </li>
    </ul>
  </StepCard>
</template>

<script setup>
import { computed, reactive } from 'vue'

import { api } from '@/api/client'
import { COVERAGE_LABELS, DEFECT_CLASSES, categoryLabel } from '@/constants/categories'

import StepCard from './StepCard.vue'

const props = defineProps({
  report: { type: Object, required: true },
})

const passRate = computed(() => {
  if (!props.report.total) return 0
  return Math.round((props.report.passed / props.report.total) * 100)
})

const expanded = reactive(new Set())
function toggle(id) {
  if (expanded.has(id)) expanded.delete(id)
  else expanded.add(id)
}

function formatJson(value) {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}
</script>

<style lang="scss" scoped>
@use '../styles/variables' as v;

.section-title {
  font-size: 0.95rem;
  margin: v.$spacing-4 0 v.$spacing-2;
}

.muted {
  color: v.$color-text-muted;
  font-size: 0.75rem;
}

.btn--ghost {
  background: v.$color-primary-soft;
  color: v.$color-primary-dark;
  text-decoration: none;
}

.stats {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: v.$spacing-3;
  margin-bottom: v.$spacing-3;

  @media (max-width: v.$breakpoint-sm) {
    grid-template-columns: repeat(2, 1fr);
  }
}

.stat {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: v.$spacing-3;
  border-radius: v.$radius-md;
  background: v.$color-bg;

  &__value {
    font-size: 1.4rem;
    font-weight: 700;
  }

  &__label {
    font-size: 0.72rem;
    color: v.$color-text-muted;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }

  &--success &__value {
    color: v.$color-success;
  }
  &--danger &__value {
    color: v.$color-danger;
  }
  &--rate &__value {
    color: v.$color-primary;
  }
}

.progress {
  height: 6px;
  border-radius: 999px;
  background: v.$color-danger-soft;
  overflow: hidden;
  margin-bottom: v.$spacing-4;

  &__bar {
    height: 100%;
    background: v.$color-success;
    transition: width 0.4s ease;
  }
}

.ai-summary {
  display: flex;
  gap: v.$spacing-3;
  background: v.$color-primary-soft;
  border: 1px solid color-mix(in srgb, v.$color-primary 25%, white);
  border-radius: v.$radius-md;
  padding: v.$spacing-4;
  margin-bottom: v.$spacing-4;

  &__icon {
    font-size: 1.2rem;
  }

  &__title {
    font-weight: 700;
    font-size: 0.85rem;
    margin-bottom: v.$spacing-1;
    color: v.$color-primary-dark;
  }

  &__text {
    margin: 0;
    font-size: 0.85rem;
    color: v.$color-text;
    white-space: pre-line;
  }
}

.result-list {
  list-style: none;
  margin: 0;
  padding: 0;
  border: 1px solid v.$color-border;
  border-radius: v.$radius-md;
  overflow: hidden;
}

.result {
  border-bottom: 1px solid v.$color-border;

  &:last-child {
    border-bottom: none;
  }

  &--fail {
    background: color-mix(in srgb, v.$color-danger-soft 60%, white);
  }

  &__row {
    display: flex;
    align-items: center;
    gap: v.$spacing-3;
    width: 100%;
    padding: v.$spacing-2 v.$spacing-3;
    background: transparent;
    border: none;
    cursor: pointer;
    text-align: left;
    font: inherit;
    color: inherit;
  }

  &__status {
    flex-shrink: 0;
    display: grid;
    place-items: center;
    width: 1.4rem;
    height: 1.4rem;
    border-radius: 50%;
    font-weight: 700;
    font-size: 0.8rem;
    color: white;

    &--pass {
      background: v.$color-success;
    }
    &--fail {
      background: v.$color-danger;
    }
  }

  &__name {
    font-size: 0.83rem;
    font-weight: 600;
    flex-shrink: 0;
    max-width: 220px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  &__url {
    flex: 1;
    font-size: 0.76rem;
    color: v.$color-text-muted;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    min-width: 0;
  }

  &__code {
    flex-shrink: 0;
    font-family: v.$font-family-mono;
    font-weight: 700;
    font-size: 0.8rem;

    &--pass {
      color: v.$color-success;
    }
    &--fail {
      color: v.$color-danger;
    }
  }

  &__latency {
    flex-shrink: 0;
    font-size: 0.75rem;
    color: v.$color-text-muted;
    width: 4.5rem;
    text-align: right;
  }

  &__chevron {
    flex-shrink: 0;
    transition: transform 0.15s ease;
    color: v.$color-text-muted;

    &--open {
      transform: rotate(180deg);
    }
  }

  &__details {
    padding: 0 v.$spacing-4 v.$spacing-4 calc(v.$spacing-4 + 1.4rem + 0.75rem);
  }
}

.detail-grid {
  display: flex;
  gap: v.$spacing-6;
  margin-bottom: v.$spacing-3;

  &__label {
    font-size: 0.68rem;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: v.$color-text-muted;
    margin-bottom: 0.2rem;
  }
}

.detail-block {
  margin-bottom: v.$spacing-3;

  &--error &__pre {
    color: v.$color-danger;
  }

  &__pre {
    margin: 0.2rem 0 0;
    padding: v.$spacing-2 v.$spacing-3;
    background: v.$color-bg;
    border-radius: v.$radius-sm;
    font-family: v.$font-family-mono;
    font-size: 0.75rem;
    overflow-x: auto;
    white-space: pre-wrap;
    word-break: break-word;
  }
}
</style>
