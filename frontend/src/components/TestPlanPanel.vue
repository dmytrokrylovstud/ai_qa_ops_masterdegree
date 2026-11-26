<template>
  <StepCard
    :number="3"
    title="Згенеровані тест-кейси"
    :subtitle="`${active.length} тест-кейс(ів) · режим ${plan.mode} · ${plan.generation_seconds} с · ${plan.llm_usage?.total_tokens ?? 0} токенів LLM`"
  >
    <div class="metric-grid">
      <div v-for="(count, key) in byOrigin" :key="key" class="metric">
        <div class="metric__value">{{ count }}</div>
        <div class="metric__label">{{ key === 'llm' ? 'згенеровано LLM' : 'детерміновані' }}</div>
      </div>
      <div class="metric">
        <div class="metric__value">{{ stateful }}</div>
        <div class="metric__label">stateful (із setup)</div>
      </div>
      <div class="metric">
        <div class="metric__value">{{ plan.graph?.edges?.length ?? 0 }}</div>
        <div class="metric__label">ребер у графі залежностей</div>
      </div>
    </div>

    <ul class="case-list">
      <li v-for="tc in active" :key="tc.id" class="case">
        <div class="case__top">
          <span class="badge" :class="`badge--${tc.category}`">{{ categoryLabel(tc.category) }}</span>
          <strong class="case__name">{{ tc.name }}</strong>
          <span class="case__priority" title="Пріоритет Pr(t)">{{ tc.priority.toFixed(2) }}</span>
        </div>
        <div class="case__meta">
          <code>{{ tc.method }} {{ tc.path }}</code>
          <span class="case__arrow">→</span>
          <span class="case__expected">{{ tc.expected_status.join(' / ') || '—' }}</span>
          <span class="case__origin">{{ tc.origin === 'llm' ? 'LLM' : 'детерм.' }}</span>
          <span v-if="tc.setup.length" class="case__origin">setup: {{ tc.setup.map((s) => s.method + ' ' + s.path).join(' → ') }}</span>
        </div>
        <p v-if="tc.rationale" class="case__rationale">{{ tc.rationale }}</p>
        <p v-if="tc.doc_ref" class="case__doc">📄 {{ tc.doc_ref }}</p>
      </li>
    </ul>
  </StepCard>
</template>

<script setup>
import { computed } from 'vue'

import { categoryLabel } from '@/constants/categories'

import StepCard from './StepCard.vue'

const props = defineProps({
  plan: { type: Object, required: true },
})

const active = computed(() => props.plan.test_cases.filter((t) => !t.archived))
const stateful = computed(() => active.value.filter((t) => t.setup.length).length)
const byOrigin = computed(() =>
  active.value.reduce((acc, t) => {
    const key = t.origin === 'llm' ? 'llm' : 'deterministic'
    acc[key] = (acc[key] || 0) + 1
    return acc
  }, {}),
)
</script>

<style lang="scss" scoped>
@use '../styles/variables' as v;

.case-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: v.$spacing-3;
  max-height: 520px;
  overflow-y: auto;
}

.case {
  border: 1px solid v.$color-border;
  border-radius: v.$radius-md;
  padding: v.$spacing-3 v.$spacing-4;

  &__top {
    display: flex;
    align-items: center;
    gap: v.$spacing-2;
    margin-bottom: v.$spacing-1;
  }

  &__name {
    font-size: 0.9rem;
    flex: 1;
  }

  &__priority {
    font-family: v.$font-family-mono;
    font-size: 0.75rem;
    color: v.$color-text-muted;
  }

  &__meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: v.$spacing-2;
    font-size: 0.8rem;
    color: v.$color-text-muted;
  }

  &__arrow {
    opacity: 0.5;
  }

  &__expected {
    font-family: v.$font-family-mono;
    font-weight: 600;
    color: v.$color-text;
  }

  &__origin {
    font-size: 0.72rem;
  }

  &__rationale,
  &__doc {
    margin: v.$spacing-2 0 0;
    font-size: 0.8rem;
    color: v.$color-text-muted;
  }
}
</style>
