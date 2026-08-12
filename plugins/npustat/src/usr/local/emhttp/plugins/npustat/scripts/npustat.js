/* npustat - dashboard tile poller. Bar visuals come from dynamix core CSS
   (.usage-disk); this only sets text and fill widths. */

const npustat_poll = () => {
    $.getJSON('/plugins/npustat/npustatus.php', (data) => {
        if (!data || data.error) {
            $('.npu-util').text('n/a');
            return;
        }
        const util = Math.max(0, Math.min(100, parseFloat(data.util) || 0));
        $('.npu-util').html(util.toFixed(1) + '%');
        $('#npu-utilbar').css('width', util + '%');

        const freq = parseInt(data.freq, 10) || 0;
        const freqmax = parseInt(data.freqmax, 10) || 0;
        $('.npu-freq').html(freq + ' MHz');
        const fpct = freqmax > 0 ? Math.max(0, Math.min(100, (freq / freqmax) * 100)) : 0;
        $('#npu-freqbar').css('width', fpct + '%');

        $('.npu-mem').html(data.memfmt);
    });
};
