(() => {
    'use strict';
    const box = document.getElementById('quiz-regrade-job');
    if (!box) return;
    const status = box.querySelector('[role=status]');
    let retries = 0;
    async function poll() {
        try {
            const response = await fetch(box.dataset.poll, {
                method:'POST', credentials:'same-origin',
                headers:{'Content-Type':'application/json', 'X-CSRFToken':box.querySelector('[name=csrfmiddlewaretoken]').value},
                body:JSON.stringify({action:'job', id:box.dataset.job}),
            });
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || 'Chưa lấy được trạng thái. Tải lại trang để thử lại.');
            if (data.state === 'queued' || data.state === 'running') {
                status.textContent = data.state === 'queued' ? 'Đã xếp hàng; đang chờ máy chủ xử lý.' : 'Đang chấm lại. Điểm được cập nhật khi xử lý xong.';
                if (!document.hidden) retries = 0;
                setTimeout(poll, document.hidden ? 10000 : 2500);
            } else {
                status.textContent = data.message || 'Đã xử lý xong. Mở lịch sử để kiểm tra kết quả.';
                history.replaceState(null, '', location.pathname);
            }
        } catch (error) {
            status.textContent = error.message;
            if (++retries <= 3) setTimeout(poll, 5000);
        }
    }
    poll();
})();
