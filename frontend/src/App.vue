<template>
  <AppToasts />

  <header class="hero">
    <h1 class="hero__title">🧠 AI QA Ops — інтелектуальна платформа тестування API</h1>
    <p class="hero__subtitle">
      Документація (OpenAPI, Postman, Markdown) → проміжне представлення з правилами → детерміновані та LLM-тести →
      виконання з багаторівневим оракулом → дефект-репорти з посиланням на документацію.
    </p>
  </header>

  <SpecUploadForm :loading="loading.spec" @uploaded="onUploadSpec" />

  <EndpointsPanel
    v-if="spec"
    :spec="spec"
    :loading="loading.tests"
    @generate="onGenerateTests"
  />

  <VersionPanel
    v-if="spec && (spec.version_no ?? 1) > 1"
    :spec-id="spec.spec_id"
    :project="spec.project"
    :version-no="spec.version_no"
    :regeneration="regeneration"
    :loading="loading.tests"
    @regenerate="onRegenerate"
  />

  <TestPlanPanel v-if="plan" :plan="plan" />

  <RunPanel
    v-if="plan"
    :loading="loading.run"
    :initial-base-url="spec?.base_url ?? ''"
    @run="onRunTests"
  />

  <ReportPanel v-if="report" :report="report" />
</template>

<script setup>
import { reactive, ref } from 'vue'

import { api } from '@/api/client'
import AppToasts from '@/components/AppToasts.vue'
import EndpointsPanel from '@/components/EndpointsPanel.vue'
import ReportPanel from '@/components/ReportPanel.vue'
import RunPanel from '@/components/RunPanel.vue'
import SpecUploadForm from '@/components/SpecUploadForm.vue'
import TestPlanPanel from '@/components/TestPlanPanel.vue'
import VersionPanel from '@/components/VersionPanel.vue'
import { useToasts } from '@/composables/useToasts'

const toasts = useToasts()

const spec = ref(null)
const plan = ref(null)
const report = ref(null)
const regeneration = ref(null)

const loading = reactive({
  spec: false,
  tests: false,
  run: false,
})

async function onUploadSpec(payload) {
  loading.spec = true
  plan.value = null
  report.value = null
  regeneration.value = null
  try {
    spec.value = await api.uploadSpec(payload)
    toasts.success(`Знайдено ${spec.value.endpoint_count} ендпоінт(ів) і ${spec.value.rule_count} правил у «${spec.value.title}»`)
  } catch (error) {
    toasts.error(error.message)
  } finally {
    loading.spec = false
  }
}

async function onGenerateTests(mode = 'hybrid') {
  if (!spec.value) return
  loading.tests = true
  report.value = null
  try {
    plan.value = await api.generateTests(spec.value.spec_id, mode)
    toasts.success(`Згенеровано ${plan.value.test_cases.length} тест-кейс(ів)`)
  } catch (error) {
    toasts.error(error.message)
  } finally {
    loading.tests = false
  }
}

async function onRegenerate() {
  loading.tests = true
  try {
    const result = await api.regenerate(spec.value.spec_id)
    plan.value = result.plan
    regeneration.value = result.report
    toasts.success(`Оновлено: виправлено ${result.report.patched}, згенеровано ${result.report.regenerated + result.report.new}`)
  } catch (error) {
    toasts.error(error.message)
  } finally {
    loading.tests = false
  }
}

async function onRunTests({ baseUrl, defaultHeaders }) {
  if (!spec.value) return
  loading.run = true
  try {
    report.value = await api.runTests(spec.value.spec_id, { baseUrl, defaultHeaders })
    toasts.success(`Готово: ${report.value.passed}/${report.value.total} тестів пройдено`)
  } catch (error) {
    toasts.error(error.message)
  } finally {
    loading.run = false
  }
}
</script>

<style lang="scss" scoped>
@use './styles/variables' as v;

.hero {
  margin-bottom: v.$spacing-8;

  &__title {
    margin: 0 0 v.$spacing-2;
    font-size: 1.6rem;
  }

  &__subtitle {
    margin: 0;
    color: v.$color-text-muted;
    font-size: 0.9rem;
    max-width: 640px;
  }
}
</style>
