import argparse
import socket
import threading
import time
import urllib.request
import webbrowser


def main():
    parser = argparse.ArgumentParser(description='j8buddies local shared resource library')
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--open', action='store_true', help='Open the local website in your browser')
    parser.add_argument('--empty', action='store_true', help='Do not seed sample records in a new data directory')
    parser.add_argument('--with-samples', action='store_true', help='Explicitly load sample data for development tests')
    arguments = parser.parse_args()
    import uvicorn
    from app import create_app

    local_url = f'http://127.0.0.1:{arguments.port}/j8buddies/'
    if arguments.open:
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(local_url, timeout=1) as response:
                if '<title>j8buddies' in response.read(4096).decode('utf-8', errors='ignore'):
                    print('j8buddies is already running. Opening the existing website.')
                    webbrowser.open(local_url)
                    return
        except OSError:
            pass
    print('\n  j8buddies. — Shared resource library\n')
    print(f'  This computer: {local_url}')
    try:
        addresses = sorted({entry[4][0] for entry in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET) if not entry[4][0].startswith('127.')})
        for address in addresses:
            print(f'  Network candidate: http://{address}:{arguments.port}/j8buddies/')
    except OSError:
        pass
    print('\n  Keep this program running. Press Ctrl+C to stop.\n')

    if arguments.open:
        def open_when_ready():
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for _ in range(40):
                try:
                    with opener.open(local_url, timeout=1):
                        webbrowser.open(local_url)
                        return
                except OSError:
                    time.sleep(.25)
        threading.Thread(target=open_when_ready, daemon=True).start()

    uvicorn.run(create_app(seed=arguments.with_samples and not arguments.empty), host=arguments.host, port=arguments.port, access_log=False, server_header=False)


if __name__ == '__main__':
    main()
