import sys

from requests import HTTPError

if not sys.warnoptions:
    import warnings
    warnings.simplefilter("ignore")

import logging
import os
from argparse import ArgumentParser
from ebi_eva_common_pyutils.logger import logging_config

import eva_sub_cli
from eva_sub_cli import ENA_WEBIN_ACCOUNT_VAR, ENA_WEBIN_PASSWORD_VAR
from eva_sub_cli import orchestrator
from eva_sub_cli.exceptions import MetadataTemplateVersionException, MetadataTemplateVersionNotFoundException, \
    SubmissionStatusException, SubmissionNotFoundException, SubmissionUploadException, NoVcfsFoundException, \
    UserFileNotFoundException, DependencyNotFoundException, WebinBadCredentialsException, InvalidFileTypeError, \
    InvalidSubmissionException, DockerValidatorException, UnsupportedCliVersionException
from eva_sub_cli.call_home import CallHomeClient
from eva_sub_cli.file_utils import is_submission_dir_writable, DirLockError, DirLock
from eva_sub_cli.orchestrator import VALIDATE, SUBMIT, DOCKER, NATIVE
from eva_sub_cli.validators.validator import ALL_VALIDATION_TASKS

logger = logging_config.get_logger(__name__)

def validate_command_line_arguments(args, argparser):
    fail = False

    if args.metadata_xlsx:
        if not os.path.isfile(args.metadata_xlsx):
            print(f"Spreadsheet file {args.metadata_xlsx} is not a file")
            fail = True

    if args.metadata_json:
        if not os.path.isfile(args.metadata_json):
            print(f"JSON file {args.metadata_json} is not a file")
            fail = True

    if SUBMIT in args.tasks and (
            not (args.username or os.environ.get(ENA_WEBIN_ACCOUNT_VAR)) or
            not (args.password or os.environ.get(ENA_WEBIN_PASSWORD_VAR))):
        print("To submit your data, you need to provide a Webin username and password")
        fail = True

    if not is_submission_dir_writable(args.submission_dir):
        print(f"'{args.submission_dir}' does not have write permissions or is not a directory.")
        fail = True

    if args.nextflow_config and not os.path.isfile(args.nextflow_config):
        print(f"'{args.nextflow_config}' is not a file or does not exist.")
        fail = True

    if fail:
        argparser.print_usage()
        sys.exit(1)


def parse_args(cmd_line_args):
    argparser = ArgumentParser(prog='eva-sub-cli',
                               description='EVA Submission CLI - validate and submit data to EVA. '
                                           'For full details, please see https://github.com/EBIvariation/eva-sub-cli')
    argparser.add_argument('--version', action='version', version=f'%(prog)s {eva_sub_cli.__version__}')
    argparser.add_argument('--submission_dir', required=True, type=str,
                           help='Path to the directory where all processing is done and submission info is stored')

    metadata_group = argparser.add_argument_group('Metadata', 'Specify the metadata in a spreadsheet or in a JSON file')
    metadata_group = metadata_group.add_mutually_exclusive_group(required=True)
    metadata_group.add_argument("--metadata_json",
                                help="JSON file that describes the project, analysis, samples and files")
    metadata_group.add_argument("--metadata_xlsx",
                                help="Excel spreadsheet that describes the project, analysis, samples and files")
    argparser.add_argument('--tasks', nargs='+', choices=[VALIDATE, SUBMIT], default=[SUBMIT], type=str.lower,
                           help='Select a task to perform (default SUBMIT). VALIDATE will run the validation'
                                ' regardless of the outcome of previous runs. SUBMIT will run validate only if'
                                ' the validation was not performed successfully before and then run the submission.')
    argparser.add_argument('--validation_tasks', nargs='+', choices=ALL_VALIDATION_TASKS, default=ALL_VALIDATION_TASKS,
                           type=str.lower, help='Select only a subset of the validation tasks to run. Note that all '
                                                'tasks need to be successful for the validation to pass')
    argparser.add_argument('--executor', choices=[DOCKER, NATIVE], default=NATIVE, type=str.lower,
                           help='Select the execution type for running validation (default native)')
    credential_group = argparser.add_argument_group('Credentials', 'Specify the ENA Webin credentials you want to use '
                                                                   'to submit to the EVA')
    credential_group.add_argument("--username", help="Username for your ENA Webin account")
    credential_group.add_argument("--password", help="Password for your ENA Webin account")
    argparser.add_argument('--shallow', action='store_true', default=False, dest='shallow_validation',
                           help='Set the validation to be performed on the first 10000 records of the VCF. '
                                'Only applies if the number of records exceed 10000')
    argparser.add_argument('--nextflow_config', type=str,
                           help='Path to the configuration file that will be applied to the Nextflow process. '
                                'This will override other nextflow configuration files you might have on your filesystem')
    argparser.add_argument('--debug', action='store_true', default=False,
                           help='Set the script to output debug messages')
    args = argparser.parse_args(cmd_line_args)
    validate_command_line_arguments(args, argparser)
    return args


def main():
    exit_status = 0
    args = parse_args(sys.argv[1:])

    args.submission_dir = os.path.abspath(args.submission_dir)

    if args.debug:
        logging_config.add_stdout_handler(logging.DEBUG)
    else:
        logging_config.add_stdout_handler(logging.INFO)

    # Initialize call-home
    call_home = None
    try:
        call_home = CallHomeClient(
            submission_dir=args.submission_dir,
            executor=args.executor,
            tasks=args.tasks
        )
        call_home.send_start()
    except Exception:
        pass

    caught_exception = None
    try:
        # lock the submission directory
        with DirLock(os.path.join(args.submission_dir)) as lock:
            # Create the log file
            logging_config.add_file_handler(os.path.join(args.submission_dir, 'eva_submission.log'), logging.DEBUG)
            # Pass on all the arguments to the orchestrator
            orchestrator.orchestrate_process(call_home=call_home, **args.__dict__)

    # User errors: not displayed as exceptions, call-home records as failure with no exception
    except DirLockError as dle:
        print(f'Could not acquire the lock file for {args.submission_dir} because another process is using this '
              f'directory or a previous process did not terminate correctly. If the problem persists, remove the lock '
              f'file manually.')
        exit_status = 101
    except NoVcfsFoundException as nvfe:
        print(nvfe.message)
        exit_status = 102
    except MetadataTemplateVersionException as mte:
        print(mte.message)
        exit_status = 103
    except MetadataTemplateVersionNotFoundException as mte:
        print(mte.message)
        exit_status = 104
    except UserFileNotFoundException as ufne:
        print(ufne.message)
        exit_status = 105
    except InvalidFileTypeError as ife:
        print(ife.message)
        exit_status = 106
    except DependencyNotFoundException as dnfe:
        print(dnfe.message)
        exit_status = 107
    except WebinBadCredentialsException as wae:
        print(wae.message)
        exit_status = 108
    except InvalidSubmissionException as ise:
        print(ise.message)
        exit_status = 109
    except UnsupportedCliVersionException as ucve:
        print(ucve.message)
        exit_status = 110

    # Process errors: displayed as exceptions and sent to call-home
    except FileNotFoundError as fne:
        logger.exception(fne)
        caught_exception = fne
        exit_status = 201
    except SubmissionNotFoundException as snfe:
        logger.exception(snfe)
        caught_exception = snfe
        exit_status = 202
    except SubmissionStatusException as sse:
        logger.exception(sse)
        caught_exception = sse
        exit_status = 203
    except SubmissionUploadException as sue:
        logger.exception(sue)
        caught_exception = sue
        exit_status = 204
    except HTTPError as http_err:
        logger.exception(http_err)
        if http_err.response is not None and http_err.response.text:
            print(http_err.response.text)
        caught_exception = http_err
        exit_status = 205
    except DockerValidatorException as dve:
        logger.exception(dve)
        caught_exception = dve
        exit_status = 206
    except Exception as ex:
        logger.exception(ex)
        caught_exception = ex
        exit_status = 299

    if call_home is not None:
        if exit_status == 0:
            call_home.send_end()
        else:
            call_home.send_failure(caught_exception)

    return exit_status
