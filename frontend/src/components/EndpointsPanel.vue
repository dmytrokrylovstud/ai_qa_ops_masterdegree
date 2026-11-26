<template>
  <StepCard
    :number="2"
    title="Проміжне представлення API"
    :subtitle="`«${spec.title}» v${spec.version} · версія проєкту №${spec.version_no ?? 1} · ${spec.endpoint_count} ендпоінт(ів) · ${spec.rule_count} правил`"
  >
    <div class="metric-grid">
      <div class="metric">
        <div class="metric__value">{{ spec.endpoint_count }}</div>
        <div class="metric__label">операцій</div>
      </div>
      <div class="metric">
        <div class="metric__value">{{ schemaRules }}</div>
        <div class="metric__label">правил зі схеми</div>
      </div>
      <div class="metric">
        <div class="metric__value">{{ textRules }}</div>
        <div class="metric__label">правил з тексту (LLM)</div>
      </div>
      <div class="metric">
        <div class="metric__value">{{ spec.llm_usage?.total_tokens ?? 0 }}</div>
        <div class="metric__label">токенів на аналіз</div>
      </div>
    </div>

    <div v-if="spec.conflicts?.length" class="conflicts">
      <strong>Розбіжності між схемою і текстом (кандидати на documentation drift):</strong>
      <ul>
        <li v-for="c in spec.conflicts" :key="c">{{ c }}</li>
      </ul>
    </div>

    <ul class="endpoint-list">
      <li v-for="ep in spec.endpoints" :key="ep.operation_id" class="endpoint">
        <button class="endpoint__row" @click="toggle(ep.operation_id)">
          <span class="endpoint__method" :class="`endpoint__method--${ep.method.toLowerCase()}`">{{ ep.method }}</span>
          <code class="endpoint__path">{{ ep.path }}</code>
          <span class="endpoint__desc">{{ ep.summary || ep.description }}</span>
          <span class="endpoint__rules">{{ ep.rules.length }} правил</span>
        </button>
        <table v-if="open.has(ep.operation_id) && ep.rules.length" class="data-table rules">
          <tr>
            <th>Тип</th>
            <th>Ціль</th>
            <th>Обмеження / умова</th>
            <th>Джерело</th>
          </tr>
          <tr v-for="r in ep.rules" :key="r.id">
            <td>{{ r.type }}</td>
            <td><code>{{ r.target }}</code></td>
            <td><code>{{ r.condition || JSON.stringify(r.constraint) }}</code></td>
            <td :title="r.quote">{{ r.origin }} · {{ r.source }}</td>
          </tr>
        </table>
      </li>
    </ul>

    <div class="inline-controls">
      <select v-model="mode" class="field__input select" :disabled="loading">
        <option value="hybrid">Гібридний режим (детермінований аналіз + LLM)</option>
        <option value="deterministic">Лише детермінований (без LLM)</option>
        <option value="llm_only">Лише LLM (базовий прототип)</option>
      </select>
      <button class="btn" :disabled="loading" @click="$emit('generate', mode)">
        <span v-if="loading" class="spinner" />
        {{ loading ? 'Генерація тестів...' : 'Згенерувати тест-кейси' }}
      </button>
    </div>
  </StepCard>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'

import StepCard from './StepCard.vue'

const props = defineProps({
  spec: { type: Object, required: true },
  loading: { type: Boolean, default: false },
})
defineEmits(['generate'])

const mode = ref('hybrid')
const open = reactive(new Set())
const schemaRules = computed(() => props.spec.endpoints.reduce((n, e) => n + e.rules.filter((r) => r.origin === 'schema').length, 0))
const textRules = computed(() => props.spec.rule_count - schemaRules.value)

function toggle(id) {
  if (open.has(id)) open.delete(id)
  else open.add(id)
}
</script>

<style lang="scss" scoped>
@use '../styles/variables' as v;

.conflicts {
  background: v.$color-warning-soft;
  color: v.$color-warning;
  border-radius: v.$radius-md;
  padding: v.$spacing-3;
  font-size: 0.8rem;
  margin-bottom: v.$spacing-4;
}

.select {
  width: auto;
  flex: 1;
  min-width: 260px;
}

.endpoint-list {
  list-style: none;
  margin: 0 0 v.$spacing-4;
  padding: 0;
  border: 1px solid v.$color-border;
  border-radius: v.$radius-md;
  max-height: 420px;
  overflow-y: auto;
}

.endpoint {
  border-bottom: 1px solid v.$color-border;

  &:last-child {
    border-bottom: none;
  }

  &__row {
    display: flex;
    align-items: center;
    gap: v.$spacing-3;
    width: 100%;
    padding: v.$spacing-2 v.$spacing-3;
    font-size: 0.82rem;
    background: none;
    border: none;
    cursor: pointer;
    text-align: left;
    color: inherit;
  }

  &__method {
    flex-shrink: 0;
    width: 3.6rem;
    text-align: center;
    font-weight: 700;
    font-size: 0.68rem;
    padding: 0.15rem 0;
    border-radius: v.$radius-sm;
    color: white;
    background: #6b7280;

    &--get { background: #0369a1; }
    &--post { background: #15803d; }
    &--put { background: #b45309; }
    &--patch { background: #7c3aed; }
    &--delete { background: #b91c1c; }
  }

  &__path {
    flex-shrink: 0;
    font-weight: 600;
  }

  &__desc {
    flex: 1;
    color: v.$color-text-muted;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  &__rules {
    flex-shrink: 0;
    font-size: 0.72rem;
    color: v.$color-text-muted;
  }
}

.rules {
  margin: 0;
  background: v.$color-bg;
}
</style>
