const POSA_VERSION_ENDPOINT = "/assets/posawesome/dist/js/version.json";
const POSA_LOADER_LEGACY_URL = "/assets/posawesome/dist/js/loader.js";
const POSA_LOADER_SCRIPT_ID = "posa-loader-script";

const fetchPosBuildManifest = async () => {
	try {
		const response = await fetch(`${POSA_VERSION_ENDPOINT}?t=${Date.now()}`, {
			cache: "no-store",
		});
		if (!response.ok) {
			return null;
		}
		const payload = await response.json();
		const version = payload?.version || payload?.buildVersion;
		const assets = payload?.assets && typeof payload.assets === "object" ? payload.assets : {};
		return {
			version: typeof version === "string" && version.trim().length ? version.trim() : null,
			assets,
		};
	} catch (error) {
		console.warn("Unable to fetch POS build manifest", error);
		return null;
	}
};

const buildVersionedLoaderUrl = (version) =>
	version ? `${POSA_LOADER_LEGACY_URL}?v=${encodeURIComponent(version)}` : POSA_LOADER_LEGACY_URL;

const resolveLoaderUrl = (manifest) => {
	// Prefer the hashed loader URL published in version.json. Falls
	// back to the legacy un-hashed path (with `?v=`) for transitional
	// deploys where an old build is still serving the manifest.
	const fromAssets = manifest?.assets?.loader;
	if (typeof fromAssets === "string" && fromAssets.trim().length) {
		return fromAssets.trim();
	}
	return buildVersionedLoaderUrl(manifest?.version);
};

const ensurePosBootController = async () => {
	const manifest = await fetchPosBuildManifest();
	const version = manifest?.version || "";
	const loaderUrl = resolveLoaderUrl(manifest);
	const existingScript = document.getElementById(POSA_LOADER_SCRIPT_ID);

	// `data-build-version` survives across page mounts; reuse the in-flight
	// boot controller when the requested version + URL match.
	if (
		existingScript &&
		existingScript.getAttribute("data-build-version") === version &&
		existingScript.getAttribute("src") === loaderUrl &&
		typeof window.startPosBoot === "function"
	) {
		return;
	}

	if (existingScript) {
		existingScript.remove();
	}

	await new Promise((resolve, reject) => {
		const script = document.createElement("script");
		script.id = POSA_LOADER_SCRIPT_ID;
		script.type = "module";
		script.async = true;
		script.src = loaderUrl;
		script.setAttribute("data-build-version", version);
		script.onload = () => resolve();
		script.onerror = () =>
			reject(new Error(`Failed to load POS boot controller (${version || "unversioned"})`));
		document.head.appendChild(script);
	});
};

frappe.pages["posapp"].on_page_load = async function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: "POS Awesome",
		single_column: true,
	});
	const pageRef = (wrapper && wrapper.page) || page;

	// Override Frappe router to let Vue Router handle internal POS routes without
	// blocking unrelated Desk routes like /app/pos-profile or /desk/pos-profile.
	if (!pageRef._original_route) {
		const original_route = frappe.router.route;
		frappe.router.route = async function () {
			const path = window.location.pathname;
			if (
				path === "/app/posapp" ||
				path.startsWith("/app/posapp/") ||
				path === "/app/pos" ||
				path.startsWith("/app/pos/") ||
				path === "/desk/posapp" ||
				path.startsWith("/desk/posapp/") ||
				path === "/desk/pos" ||
				path.startsWith("/desk/pos/")
			) {
				return;
			}
			return await original_route.apply(this, arguments);
		};
		pageRef._original_route = original_route;
	}

	try {
		await ensurePosBootController();
		await window.startPosBoot({ pageRef });
	} catch (error) {
		console.error("Unable to start POS boot controller", error);
		frappe.msgprint({
			title: "POS Awesome",
			indicator: "red",
			message:
				"POS app failed to start before the boot controller could run. Reload /app/posapp and try again.",
		});
	}
};

frappe.pages["posapp"].on_page_unload = function (wrapper) {
	if (wrapper && wrapper.page && wrapper.page._original_route) {
		frappe.router.route = wrapper.page._original_route;
		wrapper.page._original_route = null;
	}

	if (
		wrapper &&
		wrapper.page &&
		wrapper.page._posaTaxInclusiveHandler &&
		frappe.realtime &&
		typeof frappe.realtime.off === "function"
	) {
		frappe.realtime.off("pos_profile_registered", wrapper.page._posaTaxInclusiveHandler);
		wrapper.page._posaTaxInclusiveHandler = null;
	}

	if (
		wrapper &&
		wrapper.page &&
		wrapper.page.$PosApp &&
		typeof wrapper.page.$PosApp.unmount === "function"
	) {
		wrapper.page.$PosApp.unmount();
		wrapper.page.$PosApp = null;
	}
};
