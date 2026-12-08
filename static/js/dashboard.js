document.addEventListener("DOMContentLoaded", function () {
    // Auto-dismiss info/success flash banners after 5 seconds
    const alerts = document.querySelectorAll(".alert-success, .alert-info");
    alerts.forEach(function (el) {
        setTimeout(function () {
            el.style.transition = "opacity 0.4s ease";
            el.style.opacity = "0";
            setTimeout(function () { el.remove(); }, 400);
        }, 5000);
    });
});
