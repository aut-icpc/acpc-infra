<?php
// Isolated transport probe. No DOMjudge credentials, production API, or daemon changes.
// Run under the container's PHP CLI with an external 20-second timeout.
function trial(int $deadline): void {
    $listener = stream_socket_server('tcp://127.0.0.1:0');
    if (!$listener) {
        throw new RuntimeException('Cannot open loopback socket');
    }
    $address = stream_socket_get_name($listener, false);
    $pid = pcntl_fork();
    if ($pid < 0) {
        throw new RuntimeException('Cannot start test responder');
    }
    if ($pid === 0) {
        $conn = stream_socket_accept($listener, 3);
        if (!$conn) exit(2);
        stream_set_timeout($conn, 2);
        $length = 0;
        while (($line = fgets($conn)) !== false && trim($line) !== '') {
            if (preg_match('/^Content-Length: (\d+)/i', $line, $matches)) {
                $length = (int)$matches[1];
            }
        }
        if (!$length || strlen(stream_get_contents($conn, $length)) !== $length) exit(3);
        // Keep the connection established without sending any response bytes.
        sleep(4);
        fclose($conn);
        exit(0);
    }
    fclose($listener);
    // Mirror the deployed PHP setup_curl_handle() and fetch-work POST options.
    $ch = curl_init("http://$address/judgehosts/fetch-work");
    curl_setopt_array($ch, [
        CURLOPT_NOPROXY => '*',
        CURLOPT_USERAGENT => 'DOMjudge/9.0.2',
        CURLOPT_HTTPAUTH => CURLAUTH_BASIC,
        CURLOPT_USERPWD => 'probe:dummy',
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_CUSTOMREQUEST => 'POST',
        CURLOPT_POST => true,
        CURLOPT_HTTPHEADER => ['Content-Type: multipart/form-data'],
        CURLOPT_POSTFIELDS => ['hostname' => 'loopback-test'],
    ]);
    if ($deadline) curl_setopt($ch, CURLOPT_TIMEOUT_MS, $deadline);
    $start = hrtime(true);
    $response = curl_exec($ch);
    $seconds = (hrtime(true) - $start) / 1e9;
    $code = curl_errno($ch);
    pcntl_waitpid($pid, $status);
    printf("deadline_ms=%d elapsed_s=%.3f curl_errno=%d responder_status=%d\n",
           $deadline, $seconds, $code, $status);
    if ($status !== 0 || $response !== false ||
        ($deadline ? $code !== CURLE_OPERATION_TIMEDOUT || $seconds >= 4
                   : $code !== CURLE_GOT_NOTHING || $seconds < 3.9)) {
        throw new RuntimeException('Unexpected loopback result');
    }
}
trial(0);
trial(1000);
