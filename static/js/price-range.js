document.addEventListener('DOMContentLoaded', function () {
    const priceMin = document.getElementById('price-min');
    const priceMax = document.getElementById('price-max');
    const priceMinDisplay = document.getElementById('price-min-display');
    const priceMaxDisplay = document.getElementById('price-max-display');
    const priceRangeSelected = document.getElementById('price-range-selected');
    const minGap = 10;

    function updateSlider() {
        let minVal = parseFloat(priceMin.value);
        let maxVal = parseFloat(priceMax.value);

        if (maxVal - minVal < minGap) {
            if (priceMin === document.activeElement) {
                priceMin.value = maxVal - minGap;
                minVal = maxVal - minGap;
            } else {
                priceMax.value = minVal + minGap;
                maxVal = minVal + minGap;
            }
        }

        priceMinDisplay.textContent = 'R$ ' + minVal.toFixed(2).replace('.', ',');
        priceMaxDisplay.textContent = 'R$ ' + maxVal.toFixed(2).replace('.', ',');

        // Atualiza a barra destacada
        priceRangeSelected.style.left = (minVal / priceMin.max * 100) + '%';
        priceRangeSelected.style.width = ((maxVal - minVal) / priceMin.max * 100) + '%';
    }

    priceMin.addEventListener('input', updateSlider);
    priceMax.addEventListener('input', updateSlider);

    // Inicializa
    updateSlider();
});
