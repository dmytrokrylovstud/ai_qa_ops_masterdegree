<template>
  <StepCard
    number="↻"
    title="Зміни API та адаптивна регенерація"
    :subtitle="`Проєкт «${project}», версія №${versionNo}: порівняння з попередньою версією і часткове оновлення тест-сьюту`"
  >
    <div class="inline-controls">
      <button class="btn" :disabled="loading" @click="loadDiff">Показати diff</button>
      <button class="btn" :disabled="loading" @click="$emit('regenerate')">
        <span v-if="loading" class="spinner" />
        Часткова регенерація
      </button>
    </div>

    <table v-if="diff" class="data-table">
      <tr>
        <th>Зміна</th>
        <th>Елемент</th>
        <th>Ключ</th>
        <th>Сумісність</th>
      </tr>
      <tr v-for="c in diff.changes" :key="c.kind + c.key">
        <td>{{ c.kind }}</td>
        <td>{{ c.element }}</td>
        <td><code>{{ c.detail || c.key }}</code></td>
        <td>{{ c.breaking ? 'несумісна' : 'сумісна' }}</td>
      </tr>
    </table>

    <div v-if="regeneration" class="metric-grid">
      <div class="metric"><div class="metric__value">{{ regeneration.total_tests }}</div><div class="metric__label">тестів було</div></div>
      <div class="metric"><div class="metric__value">{{ regeneration.kept }}</div><div class="metric__label">без змін</div></div>
      <div class="metric"><div class="metric__value">{{ regeneration.patched }}</div><div class="metric__label">виправлено детерміновано</div></div>
      <div class="metric"><div class="metric__value">{{ regeneration.regenerated + regeneration.new }}</div><div class="metric__label">згенеровано заново</div></div>
      <div class="metric"><div class="metric__value">{{ regeneration.archived }}</div><div class="metric__label">архівовано</div></div>
      <div class="metric"><div class="metric__value">{{ regeneration.k_save }}</div><div class="metric__label">K_save</div></div>
      <div class="metric"><div class="metric__value">{{ regeneration.llm_usage?.total_tokens ?? 0 }}</div><div class="metric__label">токенів LLM</div></div>
    </div>
  </StepCard>
</template>

<script setup>
import { ref } from 'vue'

import { api } from '@/api/client'
import { useToasts } from '@/composables/useToasts'

import StepCard from './StepCard.vue'

const props = defineProps({
  specId: { type: String, required: true },
  project: { type: String, default: 'default' },
  versionNo: { type: Number, default: 1 },
  regeneration: { type: Object, default: null },
  loading: { type: Boolean, default: false },
})
defineEmits(['regenerate'])

const toasts = useToasts()
const diff = ref(null)

async function loadDiff() {
  try {
    diff.value = await api.diff(props.specId)
    toasts.success(`Змін: ${diff.value.total}, несумісних: ${diff.value.breaking}`)
  } catch (error) {
    toasts.error(error.message)
  }
}
</script>
