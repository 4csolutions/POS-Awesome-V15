<template>
	<v-row align="start" class="items px-3 py-2">
		<v-col :cols="pos_profile.posa_allow_sales_order ? 9 : 12" class="pb-2">
			<!-- Patient selection component -->
			<Patient v-if="isHealthcareInstalled" :pos_profile="pos_profile" class="mb-3" @update:patient="onPatientSelected" />
			<!-- Practitioner selection component -->
			<div v-if="isHealthcareInstalled" class="practitioner-input-wrapper mb-3">
				<v-autocomplete
						v-model="selectedPractitioner"
						:items="practitioners"
						item-title="practitioner_name"
						item-value="name"
						:label="frappe._('Practitioner *')"
						prepend-inner-icon="mdi-doctor"
						density="compact"
						variant="solo"
						color="primary"
						class="sleek-field pos-themed-input w-100"
						hide-details
						:clearable="!isPractitionerLocked"
						:readonly="isPractitionerLocked"
						:loading="loadingPractitioners"
					>
						<template #item="{ props: itemProps, item }">
							<v-list-item v-bind="itemProps" :subtitle="item.raw.department || item.raw.name"></v-list-item>
						</template>
					</v-autocomplete>
			</div>
			<!-- Customer selection component (hidden when Healthcare is installed) -->
			<Customer v-show="!isHealthcareInstalled" ref="customerComponent" />

			<!-- Fetch Medication Requests Button -->
			<div v-if="isHealthcareInstalled && patientId" class="mt-2 text-right">
				<v-btn
					color="primary"
					variant="tonal"
					density="comfortable"
					size="small"
					:loading="fetchingMedications"
					@click="fetchMedicationRequests"
				>
					<v-icon start>mdi-pill</v-icon>
					Fetch Medication
				</v-btn>
			</div>
		</v-col>
		<!-- Invoice Type Selection (Only shown if sales orders are allowed) -->
		<v-col v-if="pos_profile.posa_allow_sales_order" cols="3" class="pb-4">
			<v-select
				density="compact"
				hide-details
				variant="solo"
				color="primary"
				class="sleek-field pos-themed-input"
				:items="invoiceTypes"
				:label="frappe._('Type')"
				:model-value="modelValue"
				@update:model-value="$emit('update:modelValue', $event)"
				:disabled="modelValue == 'Return'"
			></v-select>
		</v-col>

		<FetchMedicationsDialog
			v-model="showMedicationsDialog"
			:patientId="patientId"
			:posProfile="props.pos_profile"
			@add-medications="handleAddMedications"
		/>
	</v-row>
</template>

<script setup>
import { ref, onMounted } from "vue";
import { storeToRefs } from "pinia";
import Customer from "../customer/Customer.vue";
import Patient from "../customer/Patient.vue";
import FetchMedicationsDialog from "./FetchMedicationsDialog.vue";
import { useToastStore } from "../../../stores/toastStore.js";
import { useInvoiceStore } from "../../../stores/invoiceStore.js";
import { usePatientsStore } from "../../../stores/patientsStore.js";

const props = defineProps({
	pos_profile: {
		type: Object,
		required: true,
		default: () => ({}),
	},
	invoiceTypes: {
		type: Array,
		default: () => ["Invoice", "Order", "Quotation"],
	},
	modelValue: {
		type: String,
		default: "Invoice",
	},
});

defineEmits(["update:modelValue"]);

const frappe = window.frappe;
const toastStore = useToastStore();
const invoiceStore = useInvoiceStore();
const patientsStore = usePatientsStore();
const { selectedPatient: patientId, selectedPractitioner, isPractitionerLocked } =
	storeToRefs(patientsStore);

const customerComponent = ref(null);
const fetchingMedications = ref(false);
const showMedicationsDialog = ref(false);
const isHealthcareInstalled = ref(false);
const practitioners = ref([]);
const loadingPractitioners = ref(false);

const fetchPractitioners = async () => {
	loadingPractitioners.value = true;
	try {
		const response = await frappe.call({
			method: "posawesome.posawesome.api.patient.get_practitioners",
		});
		practitioners.value = response.message || [];
	} catch (e) {
		console.error("Error fetching practitioners", e);
	} finally {
		loadingPractitioners.value = false;
	}
};

const checkHealthcareInstalled = async () => {
	try {
		if (window.frappe?.boot?.installed_apps) {
			isHealthcareInstalled.value = window.frappe.boot.installed_apps.includes("healthcare");
			if (isHealthcareInstalled.value) {
				fetchPractitioners();
			}
			return;
		}
		const response = await frappe.call({
			method: "posawesome.posawesome.api.patient.is_healthcare_installed"
		});
		isHealthcareInstalled.value = !!response.message;
		if (isHealthcareInstalled.value) {
			fetchPractitioners();
		}
	} catch (e) {
		console.error("Error checking healthcare installation", e);
	}
};

onMounted(() => {
	checkHealthcareInstalled();
});

const onPatientSelected = (val) => {
	patientsStore.setSelectedPatient(val || null);
};

const fetchMedicationRequests = () => {
    if (!patientId.value) {
        toastStore.show({
            title: "Please select a patient first",
            color: "warning"
        });
        return;
    }
    showMedicationsDialog.value = true;
};

const handleAddMedications = (selectedItems, practitioner = null) => {
    if (practitioner) {
        patientsStore.setSelectedPractitioner(practitioner);
        patientsStore.setPractitionerLocked(true);
    }
    let addedCount = 0;
    for (const item of selectedItems) {
        invoiceStore.addItem(item);
        addedCount++;
    }
    if (addedCount > 0) {
        toastStore.show({
            title: `Added ${addedCount} medication(s) to invoice`,
            color: "success"
        });
    }
};

// Expose focus method for parent
const focusCustomerSearch = () => {
	if (customerComponent.value && typeof customerComponent.value.focusCustomerSearch === "function") {
		customerComponent.value.focusCustomerSearch();
	}
};

const selectFirstCustomer = () => {
	if (customerComponent.value && typeof customerComponent.value.selectFirstCustomer === "function") {
		customerComponent.value.selectFirstCustomer();
	}
};

const openNewCustomer = () => {
	if (customerComponent.value && typeof customerComponent.value.openNewCustomer === "function") {
		customerComponent.value.openNewCustomer();
	}
};

defineExpose({
	focusCustomerSearch,
	selectFirstCustomer,
	openNewCustomer,
});
</script>

<style scoped>
.practitioner-input-wrapper {
	width: 100%;
	max-width: 100%;
	padding-right: 1.5rem;
	box-sizing: border-box;
}
</style>
