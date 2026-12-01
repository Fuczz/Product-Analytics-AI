(() => {
  const searchInput = document.querySelector("[data-search-suggest]");
  const searchOptions = document.getElementById("product-search-suggestions");
  if (searchInput && searchOptions) {
    let suggestTimer;
    let activeRequest;
    searchInput.addEventListener("input", () => {
      clearTimeout(suggestTimer);
      activeRequest?.abort();
      const query = searchInput.value.trim();
      if (query.length < 2) {
        searchOptions.replaceChildren();
        return;
      }
      suggestTimer = setTimeout(async () => {
        activeRequest = new AbortController();
        try {
          const response = await fetch(`/shop/api/suggest?q=${encodeURIComponent(query)}`, {
            signal: activeRequest.signal,
            headers: { Accept: "application/json" },
          });
          if (!response.ok) return;
          const data = await response.json();
          const values = [
            ...data.products.map((item) => item.name),
            ...data.categories.map((item) => item.name),
            ...data.keywords,
          ];
          searchOptions.replaceChildren(...[...new Set(values)].slice(0, 10).map((value) => {
            const option = document.createElement("option");
            option.value = value;
            return option;
          }));
        } catch (error) {
          if (error.name !== "AbortError") searchOptions.replaceChildren();
        }
      }, 250);
    });
  }

  const dismissButton = document.querySelector("[data-dismiss-announcement]");
  const announcement = document.getElementById("announcement");
  dismissButton?.addEventListener("click", () => announcement?.remove());

  const assistantPanel = document.getElementById("shop-assistant-panel");
  const assistantOpen = document.querySelector("[data-assistant-open]");
  const assistantClose = document.querySelector("[data-assistant-close]");
  const assistantForm = document.querySelector("[data-assistant-form]");
  const assistantLog = document.querySelector("[data-assistant-log]");
  const assistantStatus = document.querySelector("[data-assistant-status]");
  const assistantQuestion = document.getElementById("assistant-question");
  const assistantImage = document.getElementById("assistant-image");
  const assistantFileName = document.querySelector("[data-assistant-file]");
  const assistantHistory = [];
  let assistantProductContext = [];
  const closeAssistant = () => {
    if (!assistantPanel || assistantPanel.hidden) return;
    assistantPanel.hidden = true;
    assistantOpen?.setAttribute("aria-expanded", "false");
    assistantOpen?.focus();
  };
  assistantOpen?.addEventListener("click", () => {
    if (!assistantPanel) return;
    assistantPanel.hidden = !assistantPanel.hidden;
    assistantOpen.setAttribute("aria-expanded", String(!assistantPanel.hidden));
    if (!assistantPanel.hidden) assistantQuestion?.focus();
  });
  assistantClose?.addEventListener("click", closeAssistant);
  assistantPanel?.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { event.preventDefault(); closeAssistant(); }
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) assistantForm?.requestSubmit();
  });
  assistantImage?.addEventListener("change", () => {
    const file = assistantImage.files?.[0];
    if (assistantFileName) assistantFileName.textContent = file ? file.name : "";
    if (file && assistantStatus) assistantStatus.textContent = "Ảnh chỉ được xử lý để tìm sản phẩm trong cửa hàng.";
  });
  const assistantMessage = (text, kind = "bot") => {
    const node = document.createElement("p");
    node.className = `assistant-message assistant-message--${kind}`;
    node.textContent = text;
    assistantLog?.append(node);
    if (assistantLog) assistantLog.scrollTop = assistantLog.scrollHeight;
    return node;
  };
  assistantForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!assistantQuestion || !assistantLog || !assistantStatus) return;
    const question = assistantQuestion.value.trim();
    const file = assistantImage?.files?.[0];
    if (!question && !file) { assistantStatus.textContent = "Nhập câu hỏi hoặc chọn ảnh trước nhé."; return; }
    if (file && file.size > 5 * 1024 * 1024) { assistantStatus.textContent = "Ảnh tìm kiếm tối đa 5 MB."; return; }
    assistantMessage(file ? `Tìm sản phẩm theo ảnh: ${file.name}${question ? ` · ${question}` : ""}` : question, "user");
    const historyForRequest = assistantHistory.slice(-6);
    assistantStatus.textContent = "Đang tìm trong catalog…";
    const submit = assistantForm.querySelector('[type="submit"]');
    submit.disabled = true;
    try {
      const formData = new FormData(assistantForm);
      formData.set("conversation", JSON.stringify(historyForRequest));
      formData.set("context_product_ids", JSON.stringify(assistantProductContext));
      const response = await fetch("/shop/api/assistant", { method: "POST", body: formData,
        headers: { Accept: "application/json" } });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "Không thể tìm sản phẩm lúc này.");
      const answer = result.answer || "Đây là những sản phẩm phù hợp mình tìm được.";
      assistantMessage(answer);
      assistantHistory.push({ role: "user", content: question || "Tìm sản phẩm theo ảnh" },
        { role: "assistant", content: answer });
      if (result.intent !== "conversation") {
        assistantProductContext = (result.products || []).map((product) => product.product_id).filter(Boolean).slice(0, 8);
      }
      if (assistantHistory.length > 8) assistantHistory.splice(0, assistantHistory.length - 8);
      if (result.products?.length) {
        const list = document.createElement("div");
        list.className = "assistant-products";
        const attributionQuery = question || (file ? "Tìm bằng ảnh" : "");
        result.products.forEach((product, index) => {
          const card = document.createElement("a");
          card.className = "assistant-product";
          const attribution = new URLSearchParams({ ref: "assistant", q: attributionQuery,
            pos: String(index + 1), mode: `assistant-${result.search_type || "text"}` });
          card.href = `/shop/products/${encodeURIComponent(product.slug)}?${attribution}`;
          const img = document.createElement("img");
          img.src = product.matched_image || product.image_url || "/static/products/doi-song.svg";
          img.alt = ""; img.loading = "lazy"; img.width = 56; img.height = 56;
          const text = document.createElement("span"); text.className = "assistant-product-copy";
          const name = document.createElement("strong"); name.textContent = product.name;
          const price = document.createElement("span");
          price.textContent = `${new Intl.NumberFormat("vi-VN").format(product.price || 0)} ₫ · ${product.stock > 0 ? "Còn hàng" : "Tạm hết"}`;
          text.append(name, price);
          if (typeof product.similarity === "number") {
            const score = document.createElement("small"); score.textContent = `Độ tương đồng ${(product.similarity * 100).toFixed(0)}%`; text.append(score);
          }
          card.append(img, text); list.append(card);
        });
        assistantLog.append(list); assistantLog.scrollTop = assistantLog.scrollHeight;
      }
      if (result.source === "ollama_rag") {
        assistantStatus.textContent = "Đã dùng Ollama local để diễn đạt kết quả catalog đã truy xuất.";
      } else if (result.search_type === "multimodal") {
        assistantStatus.textContent = "Đã kết hợp ảnh và mô tả để tìm trong catalog.";
      } else if (result.search_type === "image") {
        assistantStatus.textContent = "Đã so sánh ảnh với gallery sản phẩm.";
      } else {
        assistantStatus.textContent = result.search_methods?.includes("text-to-image")
          ? "Đã kết hợp tìm kiếm catalog và embedding đa phương thức ảnh–văn bản."
          : "Đã tìm trong catalog bằng từ khóa và embedding văn bản.";
      }
      assistantQuestion.value = "";
      if (assistantImage) assistantImage.value = "";
      if (assistantFileName) assistantFileName.textContent = "";
    } catch (error) {
      assistantMessage(error.message, "error");
      assistantStatus.textContent = "Tìm kiếm chưa hoàn tất.";
    } finally {
      submit.disabled = false;
      assistantQuestion.focus();
    }
  });

  const couponButton = document.querySelector("[data-coupon-apply]");
  const couponInput = document.getElementById("coupon-code");
  const couponFeedback = document.querySelector("[data-coupon-feedback]");
  couponButton?.addEventListener("click", async () => {
    if (!couponInput || !couponFeedback) return;
    const csrf = document.querySelector('input[name="csrf_token"]')?.value || "";
    couponButton.disabled = true;
    couponFeedback.textContent = "Đang kiểm tra mã…";
    try {
      const body = new URLSearchParams({ csrf_token: csrf, code: couponInput.value });
      const response = await fetch("/shop/checkout/coupon-preview", { method: "POST", body,
        headers: { Accept: "application/json", "Content-Type": "application/x-www-form-urlencoded" } });
      const result = await response.json();
      if (!response.ok || !result.ok) throw new Error(result.message || "Không áp dụng được mã ưu đãi.");
      couponInput.value = result.code;
      document.querySelectorAll("[data-checkout-discount]").forEach((node) => {
        node.textContent = `− ${new Intl.NumberFormat("vi-VN").format(result.discount)} ₫`;
      });
      document.querySelectorAll("[data-checkout-total]").forEach((node) => {
        node.textContent = `${new Intl.NumberFormat("vi-VN").format(result.total)} ₫`;
      });
      couponFeedback.textContent = result.code ? "Đã áp dụng mã ưu đãi." : "Đã bỏ mã ưu đãi.";
      couponFeedback.dataset.state = "success";
    } catch (error) {
      couponFeedback.textContent = error.message;
      couponFeedback.dataset.state = "error";
    } finally {
      couponButton.disabled = false;
    }
  });

  document.querySelectorAll("[data-product-gallery]").forEach((gallery) => {
    const main = gallery.querySelector("[data-gallery-main]");
    gallery.querySelectorAll("[data-gallery-image]").forEach((button) => {
      button.addEventListener("click", () => {
        if (!main) return;
        main.src = button.dataset.galleryImage;
        main.alt = button.dataset.galleryAlt || "Ảnh sản phẩm";
        gallery.querySelectorAll("[data-gallery-image]").forEach((thumb) => {
          thumb.removeAttribute("aria-current");
        });
        button.setAttribute("aria-current", "true");
      });
    });
  });

  const heroCarousel = document.querySelector("[data-hero-carousel]");
  if (heroCarousel) {
    const slides = [...heroCarousel.querySelectorAll("[data-hero-slide]")];
    const dots = [...heroCarousel.querySelectorAll("[data-hero-dot]")];
    const toggle = heroCarousel.querySelector("[data-hero-toggle]");
    if (slides.length > 1) {
      let active = 0;
      let paused = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      let timer;
      const stop = () => { window.clearInterval(timer); timer = undefined; };
      const syncToggle = () => {
        if (!toggle) return;
        toggle.setAttribute("aria-pressed", String(paused));
        toggle.setAttribute("aria-label", paused ? "Tiếp tục trình chiếu" : "Tạm dừng trình chiếu");
        toggle.textContent = paused ? "▶" : "Ⅱ";
      };
      const show = (index) => {
        active = (index + slides.length) % slides.length;
        slides.forEach((slide, i) => {
          const selected = i === active;
          slide.classList.toggle("is-active", selected);
          slide.setAttribute("aria-hidden", String(!selected));
          slide.inert = !selected;
        });
        dots.forEach((dot, i) => {
          const selected = i === active;
          dot.classList.toggle("is-active", selected);
          dot.setAttribute("aria-current", String(selected));
        });
      };
      const start = () => {
        stop();
        if (!paused && !document.hidden && !heroCarousel.matches(":hover") && !heroCarousel.contains(document.activeElement)) {
          timer = window.setInterval(() => show(active + 1), 6000);
        }
      };
      heroCarousel.querySelector("[data-hero-prev]")?.addEventListener("click", () => { show(active - 1); start(); });
      heroCarousel.querySelector("[data-hero-next]")?.addEventListener("click", () => { show(active + 1); start(); });
      dots.forEach((dot) => dot.addEventListener("click", () => { show(Number(dot.dataset.heroDot)); start(); }));
      toggle?.addEventListener("click", () => { paused = !paused; syncToggle(); start(); });
      heroCarousel.addEventListener("mouseenter", stop);
      heroCarousel.addEventListener("mouseleave", start);
      heroCarousel.addEventListener("focusin", stop);
      heroCarousel.addEventListener("focusout", (event) => {
        if (!heroCarousel.contains(event.relatedTarget)) start();
      });
      document.addEventListener("visibilitychange", start);
      syncToggle();
      start();
    }
  }

  const panel = document.getElementById("category-panel");
  const scrim = document.getElementById("category-scrim");
  const triggers = [...document.querySelectorAll("[data-category-open]")];
  const closeButtons = [...document.querySelectorAll("[data-category-close]")];
  if (!panel || !scrim || !triggers.length) return;

  let returnFocus = null;
  const setExpanded = (expanded) => triggers.forEach((trigger) => trigger.setAttribute("aria-expanded", String(expanded)));
  const openPanel = (trigger) => {
    if (!panel.hidden) return closePanel();
    returnFocus = trigger;
    panel.hidden = false;
    scrim.hidden = false;
    document.body.classList.add("menu-open");
    setExpanded(true);
    requestAnimationFrame(() => panel.querySelector("a, button")?.focus());
  };
  const closePanel = () => {
    if (panel.hidden) return;
    panel.hidden = true;
    scrim.hidden = true;
    document.body.classList.remove("menu-open");
    setExpanded(false);
    returnFocus?.focus();
  };

  triggers.forEach((trigger) => trigger.addEventListener("click", () => openPanel(trigger)));
  closeButtons.forEach((button) => button.addEventListener("click", closePanel));
  panel.addEventListener("click", (event) => {
    if (event.target.closest("a")) closePanel();
  });
  document.addEventListener("keydown", (event) => {
    if (panel.hidden) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closePanel();
      return;
    }
    if (event.key !== "Tab") return;
    const focusable = [...panel.querySelectorAll('a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])')];
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  });
})();
